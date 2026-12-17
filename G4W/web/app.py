from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from datetime import datetime, time as time_of_day, timezone
from hmac import compare_digest
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from generic_wechat_agent.appointment_booking.callback import AppointmentConversation
from generic_wechat_agent.appointment_booking.store import AppointmentBookingStore
from generic_wechat_agent.customer_feedback import CustomerFeedbackStore, FeedbackConversation
from generic_wechat_agent.coupon_redemption import CouponRedemptionStore
from generic_wechat_agent.conversation_labels import ConversationLabelStore
from generic_wechat_agent.message_bookmarks.store import BookmarkStore
from generic_wechat_agent.conversation_drafts.store import ConversationDraftStore
from generic_wechat_agent.conversation_search import search_messages
from generic_wechat_agent.conversation_search.export import serialize_search_results
from generic_wechat_agent.conversation_activity import summarize_conversation_activity
from generic_wechat_agent.conversation_todos import extract_conversation_todos
from generic_wechat_agent.quick_replies import QuickReplyStore
from generic_wechat_agent.faq_handoff.catalog import FAQCatalog
from generic_wechat_agent.faq_handoff.handoff import HandoffStore
from generic_wechat_agent.faq_manager import FAQManagerStore
from generic_wechat_agent.order_lookup import reply_for as order_lookup_reply_for
from generic_wechat_agent.order_lookup import preview_csv as preview_order_csv
from generic_wechat_agent.order_lookup import publish_csv as publish_order_csv
from generic_wechat_agent.service_menu import ServiceMenuStore
from generic_wechat_agent.service_orders import ServiceOrderStore, reply_for as service_order_reply_for
from generic_wechat_agent.lead_capture import LeadCaptureStore
from generic_wechat_agent.keyword_replies import KeywordReplyStore
from generic_wechat_agent.resource_pickup import ResourcePickupStore
from generic_wechat_agent.rich_menus import RichMenuStore
from generic_wechat_agent.rich_menus.callback import resolve_click
from generic_wechat_agent.reader_polls import ReaderPollConversation, ReaderPollStore
from generic_wechat_agent.conversation_surveys import SurveyConversation, SurveyStore
from generic_wechat_agent.scheduled_messages.store import ScheduledMessageStore
from generic_wechat_agent.service_inbox import ServiceInboxStore
from generic_wechat_agent.handoff_export import build_handoff
from generic_wechat_agent.scheduled_posts import ScheduledPosts

from ..channels.adapters import CLIChannel, WebChatChannel, WebhookChannel, WeixinChannelAdapter
from ..channels.base import ChannelRegistry, InboundMessage
from ..channels.runtime import BINDING, PersonalRuntime, configured_responder
from ..core.config import Config
from ..core.scheduler import QuietHours
from ..core.storage import JsonStore
from ..wechat.keyword_faq import faq_store, normalize_faq, reply_for
from ..wechat.official_account import OfficialAccountCustomerService, OfficialAccountMenu

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "console"


def _serialize_conversation_activity_csv(summary: dict) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["日期", "消息数", "发送者", "发送者消息数", "提示"])
    for day in summary["days"]:
        senders = day["senders"]
        hint = "所选日期范围内没有消息。" if summary["total_messages"] == 0 else ""
        if senders:
            for sender, sender_count in senders.items():
                writer.writerow([
                    day["date"], day["message_count"], sender, sender_count, hint,
                ])
        else:
            writer.writerow([day["date"], day["message_count"], "", 0, hint])
    return output.getvalue()


class ChatInput(BaseModel):
    text: str = Field(min_length=1, max_length=16_000)
    message_id: str | None = Field(default=None, min_length=1, max_length=128)

    def message(self) -> InboundMessage:
        if self.message_id is None:
            return InboundMessage(self.text)
        return InboundMessage(self.text, self.message_id)


class MessageBookmarkInput(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=128)
    message_index: int = Field(ge=0)
    tags: list[str] | None = Field(default=None, max_length=20)
    note: str = Field(default="", max_length=2_000)


class MessageBookmarkTagsInput(BaseModel):
    tags: list[str] | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=2_000)


class WebhookInput(ChatInput):
    message_id: str = Field(min_length=1, max_length=128)


class FactInput(BaseModel):
    subject: str = Field(min_length=1, max_length=1_000)
    predicate: str = Field(min_length=1, max_length=1_000)
    object: str = Field(min_length=1, max_length=1_000)
    confidence: float = Field(default=1, ge=0, le=1)


class ReminderInput(BaseModel):
    content: str = Field(min_length=1, max_length=1_000)
    due_at: str | float
    recurrence_seconds: int = Field(default=0, ge=0, le=31_536_000)


class DocumentInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=500_000)


class ResearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=1_000)
    follow_up: str | float | None = None


class ErasureInput(BaseModel):
    topic: str = Field(min_length=1, max_length=1_000)


class ApprovalInput(BaseModel):
    confirm: bool = Field(strict=True)


class KeywordFaqGroup(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    keywords: list[str] = Field(min_length=1, max_length=24)
    answer: str = Field(default="", max_length=4000)
    lead_form_id: str | None = Field(default=None, max_length=80)


class KeywordFaqInput(BaseModel):
    groups: list[KeywordFaqGroup] = Field(default_factory=list, max_length=100)


class KeywordFaqPreviewInput(KeywordFaqInput):
    text: str = Field(min_length=1, max_length=4000)


class KeywordReplyInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    keywords: list[str] = Field(min_length=1, max_length=24)
    match_mode: Literal["contains", "exact"] = "contains"
    reply: str = Field(min_length=1, max_length=4000)
    enabled: bool = True


class KeywordReplyEditInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    keywords: list[str] | None = Field(default=None, min_length=1, max_length=24)
    match_mode: Literal["contains", "exact"] | None = None
    reply: str | None = Field(default=None, min_length=1, max_length=4000)
    enabled: bool | None = None


class KeywordReplyEnabledInput(BaseModel):
    enabled: bool


class KeywordReplyPreviewInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    draft: KeywordReplyInput | None = None
    rule_id: str | None = Field(default=None, min_length=1, max_length=64)


class FAQManagerInput(BaseModel):
    question: str = Field(min_length=1, max_length=80)
    keywords: list[str] = Field(min_length=1, max_length=24)
    match_mode: Literal["contains", "exact"] = "contains"
    answer: str = Field(min_length=1, max_length=4000)
    enabled: bool = True


class FAQManagerEditInput(BaseModel):
    question: str | None = Field(default=None, min_length=1, max_length=80)
    keywords: list[str] | None = Field(default=None, min_length=1, max_length=24)
    match_mode: Literal["contains", "exact"] | None = None
    answer: str | None = Field(default=None, min_length=1, max_length=4000)
    enabled: bool | None = None


class FAQManagerPreviewInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    draft: FAQManagerInput | None = None
    faq_id: str | None = Field(default=None, min_length=1, max_length=64)


class LeadUpdateInput(BaseModel):
    status: str | None = Field(default=None, max_length=32)
    assigned_to: str | None = Field(default=None, max_length=120)
    tag: str | None = Field(default=None, max_length=80)


class OrderLookupCsvInput(BaseModel):
    csv_text: str = Field(min_length=1, max_length=2 * 1024 * 1024)
    mapping: dict[str, str] = Field(default_factory=dict)


class FAQEntryInput(BaseModel):
    category: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=100)
    answer: str = Field(min_length=1, max_length=4000)
    source_url: str = Field(min_length=1, max_length=1000)
    effective_date: str = Field(min_length=10, max_length=10)


class FAQEntryEditInput(BaseModel):
    category: str | None = Field(default=None, max_length=100)
    question: str | None = Field(default=None, max_length=500)
    keywords: list[str] | None = Field(default=None, max_length=100)
    answer: str | None = Field(default=None, max_length=4000)
    source_url: str | None = Field(default=None, max_length=1000)
    effective_date: str | None = Field(default=None, max_length=10)


class FAQImportInput(BaseModel):
    content: str = Field(min_length=1, max_length=2 * 1024 * 1024)


class HandoffTicketUpdateInput(BaseModel):
    assigned_to: str | None = Field(default=None, max_length=120)
    status: str | None = Field(default=None, max_length=20)


class HandoffNoteInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    author: str = Field(default="", max_length=120)


class HandoffResponseInput(BaseModel):
    text: str | None = Field(default=None, max_length=4000)


class CustomerFeedbackSettingsInput(BaseModel):
    invitation_text: str = Field(min_length=1, max_length=500)


class CustomerFeedbackUpdateInput(BaseModel):
    follow_up_status: str | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, max_length=20)
    internal_note: str = Field(default="", max_length=2000)


class ServiceInboxClaimInput(BaseModel):
    operator: str = Field(default="控制台客服", min_length=1, max_length=120)


class ServiceInboxFollowUpInput(BaseModel):
    status: Literal["todo", "in_progress", "done"] | None = None
    assignee: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)
    follow_up_due_at: datetime | None = None

    @field_validator("follow_up_due_at")
    @classmethod
    def validate_follow_up_due_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("跟进截止时间必须包含时区。")
        return value


class ServiceInboxReplyInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    operator: str = Field(default="控制台客服", min_length=1, max_length=120)


class ScheduledMessageInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    scheduled_at: str | float
    operator: str = Field(default="控制台客服", min_length=1, max_length=120)


class ServiceInboxDraftInput(BaseModel):
    text: str = Field(default="", max_length=4000)
    selection_start: int = Field(default=0, ge=0, le=8000)
    selection_end: int = Field(default=0, ge=0, le=8000)


class ServiceInboxHandoffPreviewInput(BaseModel):
    redact: bool = True


class ServiceInboxHandoffExportInput(ServiceInboxHandoffPreviewInput):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ConversationLabelInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str = Field(default="#64748b", max_length=7)


class ConversationLabelUpdateInput(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    color: str | None = Field(default=None, max_length=7)


class ReplySnippetCategoryInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class ReplySnippetInput(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    category_id: str | None = Field(default=None, max_length=200)
    content: str = Field(min_length=1, max_length=4000)


class ReplySnippetPreviewInput(BaseModel):
    content: str = Field(max_length=2048)
    values: dict[str, str] = Field(default_factory=dict, max_length=100)


class ReplySnippetOrderInput(BaseModel):
    snippet_ids: list[str]


class BroadcastScheduleInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)
    recipients: list[str | dict] = Field(min_length=1, max_length=1000)
    send_at: str | float


class ServiceOrderMilestoneInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    status: str = Field(min_length=1, max_length=20)
    updated_at: str | None = Field(default=None, max_length=40)


class ServiceOrderInput(BaseModel):
    customer_id: str = Field(min_length=1, max_length=200)
    order_number: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    expected_completion: str = Field(min_length=1, max_length=10)
    milestones: list[ServiceOrderMilestoneInput] = Field(default_factory=list, max_length=100)


class ResourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    keyword: str = Field(min_length=1, max_length=80)
    download_url: str = Field(min_length=1, max_length=2000)


class ResourceUpdateInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    keyword: str = Field(min_length=1, max_length=80)
    download_url: str | None = Field(default=None, max_length=2000)


class ReaderPollInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    keyword: str = Field(min_length=1, max_length=80)
    options: list[str] = Field(min_length=2, max_length=10)
    deadline: str = Field(min_length=10, max_length=40)


class ReaderPollVoteInput(BaseModel):
    ticket: str = Field(min_length=1, max_length=128)
    option_id: str = Field(min_length=1, max_length=64)


class ConversationSurveyQuestionInput(BaseModel):
    type: Literal["choice", "text"]
    prompt: str = Field(min_length=1, max_length=200)
    options: list[str] = Field(default_factory=list, max_length=10)


class ConversationSurveyInput(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    keyword: str = Field(min_length=1, max_length=80)
    questions: list[ConversationSurveyQuestionInput] = Field(min_length=1, max_length=20)


class CouponCampaignInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    keyword: str = Field(min_length=1, max_length=80)
    valid_from: str = Field(min_length=10, max_length=40)
    valid_until: str = Field(min_length=10, max_length=40)
    instructions: str = Field(default="", max_length=2000)


class CouponRedeemInput(BaseModel):
    ticket: str = Field(min_length=1, max_length=4096)


_HUMAN_REQUEST = re.compile(
    r"转人工|人工客服|人工服务|真人客服|找真人|找客服|找工作人员|找人工|联系客服|联系工作人员|找人|"
    r"(?:talk|speak|connect|transfer)\s+(?:me\s+)?(?:to\s+)?(?:a\s+)?(?:human|person|agent)|"
    r"(?:human|person|agent)\s+(?:support|please)|customer service representative",
    re.IGNORECASE,
)


def _requests_human(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", text or "").strip().casefold()
    if normalized in {"客服", "客服人员", "人工", "真人", "human", "person", "agent"}:
        return True
    return _HUMAN_REQUEST.search(normalized) is not None


def _ticket_view(ticket: dict) -> dict:
    return {
        **ticket,
        "question": ticket.get("original_question", ""),
        "notes": ticket.get("internal_notes", []),
        "suggested_reply": ticket.get("response_text", ""),
    }


def _service_inbox_view(
    conversation: dict,
    customer_service: OfficialAccountCustomerService,
    labels: list[dict] | None = None,
) -> dict:
    state = customer_service.reply_status(
        conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
    )
    capability = customer_service.capability_status()
    return {
        **conversation,
        "customer_id": conversation.get("follower_id", ""),
        "reply_available": state["available"],
        "reply_unavailable_reason": "" if state["available"] else state["reason"],
        "reply_reason": state["reason"],
        "reply_window_expires_at": state["window_expires_at"],
        "reply_permission_state": state["permission_state"],
        "reply_permission_reason": capability["reason"],
        "labels": labels or [],
    }


def _wechat_reply_xml(recipient: str, account: str, text: str) -> bytes:
    root = ET.Element("xml")
    ET.SubElement(root, "ToUserName").text = recipient
    ET.SubElement(root, "FromUserName").text = account
    ET.SubElement(root, "CreateTime").text = str(int(time.time()))
    ET.SubElement(root, "MsgType").text = "text"
    ET.SubElement(root, "Content").text = text
    return ET.tostring(root, encoding="utf-8")


def _service_queue_position(inbox: ServiceInboxStore, conversation_id: str) -> int:
    pending = inbox.list_conversations("pending", limit=1000)
    pending.sort(key=lambda item: item.get("created_at", ""))
    return next((index for index, item in enumerate(pending, 1) if item.get("id") == conversation_id), len(pending))


def _render_faq_answer(entry: dict) -> str:
    return (
        f"{entry['answer'].strip()}\n来源：{entry['source_url']}\n匹配置信度：高\n"
        "如需人工协助，请回复「人工客服」。"
    )


def quiet_hours_from_env() -> QuietHours | None:
    window = os.environ.get("G4W_QUIET_HOURS", "")
    if not window:
        return None
    start, end = window.split("-", 1)
    zone = ZoneInfo(os.environ.get("G4W_QUIET_TIMEZONE", "UTC"))
    return QuietHours(time_of_day.fromisoformat(start), time_of_day.fromisoformat(end), zone)


def create_app(
    *, config: Config | None = None, access_token: str | None = None,
    webhook_token: str | None = None, use_model: bool = False, runtime: PersonalRuntime | None = None,
) -> FastAPI:
    config = config or Config.load()
    access_token = os.environ.get("G4W_WEB_TOKEN", "") if access_token is None else access_token
    webhook_token = os.environ.get("G4W_WEBHOOK_TOKEN", "") if webhook_token is None else webhook_token
    coupon_public_base_url = os.environ.get("G4W_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if coupon_public_base_url:
        public_url = urllib.parse.urlsplit(coupon_public_base_url)
        if public_url.scheme not in {"http", "https"} or not public_url.netloc or public_url.username or public_url.password:
            raise ValueError("G4W_PUBLIC_BASE_URL 必须是可信的 http:// 或 https:// 站点地址。")
    runtime = runtime or PersonalRuntime(
        config.state_dir, timeline_dir=config.timeline_dir, quiet_hours=quiet_hours_from_env(),
        responder=configured_responder(config.conductor_model) if use_model else None,
    )
    registry = ChannelRegistry()
    web = WebChatChannel(runtime)
    webhook = WebhookChannel(runtime, webhook_token)
    service_menu = ServiceMenuStore(config.state_dir)
    rich_menus = RichMenuStore(config.state_dir)
    registry.register(web)
    registry.register(webhook)
    registry.register(CLIChannel(runtime))
    registry.register(WeixinChannelAdapter(runtime))
    appointments = AppointmentBookingStore(config.state_dir)
    appointment_conversation = AppointmentConversation(appointments)
    customer_feedback = CustomerFeedbackStore(config.state_dir)
    feedback_conversation = FeedbackConversation(customer_feedback)
    faq_catalog = FAQCatalog(config.state_dir)
    handoffs = HandoffStore(config.state_dir)
    service_inbox = ServiceInboxStore(config.state_dir)
    message_bookmarks = BookmarkStore(config.state_dir, service_inbox)
    conversation_drafts = ConversationDraftStore(config.state_dir)
    conversation_labels = ConversationLabelStore(config.state_dir)
    reply_snippets = QuickReplyStore(config.state_dir)
    official_account_customer_service = OfficialAccountCustomerService(
        config.wechat_app_id, config.wechat_app_secret,
        api_root=os.environ.get("G4W_WECHAT_CUSTOMER_SERVICE_API_ROOT"),
    )
    official_account_menu = OfficialAccountMenu(config.wechat_app_id, config.wechat_app_secret)
    local_scheduled_delivery_log = Path(config.state_dir) / "scheduled-messages-local-deliveries.jsonl"
    local_scheduled_delivery_lock = threading.Lock()

    def send_scheduled_message(follower_id: str, content: str, message: dict) -> dict:
        conversation = service_inbox.get_conversation(message.get("conversation_id", ""))
        if conversation is None or conversation.get("follower_id") != follower_id:
            raise RuntimeError("原服务台会话或收件人已不存在，无法发送预约消息。")
        if conversation.get("status") != "active":
            raise RuntimeError("原服务台会话已关闭或尚未领取，无法发送预约消息。")
        if len(content.encode("utf-8")) > 2048:
            raise RuntimeError("消息内容超过微信公众号客服文本消息的 2048 字节限制。")
        if local_broadcast_mode:
            result = {"errcode": 0, "errmsg": "ok", "mode": "local"}
            record = {
                "conversation_id": conversation["id"],
                "user_id": follower_id,
                "content": content,
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "sent",
            }
            with local_scheduled_delivery_lock, local_scheduled_delivery_log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        else:
            availability = official_account_customer_service.reply_status(
                conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
            )
            if not availability["available"]:
                raise RuntimeError(availability["reason"])
            result = official_account_customer_service.send_text(follower_id, content)
        if isinstance(result, dict) and result.get("errcode") not in (None, 0, "0"):
            raise RuntimeError(str(result.get("errmsg") or f"微信发送失败（{result['errcode']}）。"))
        service_inbox.record_sent_reply(
            conversation["id"], conversation.get("assigned_to") or "控制台客服", content,
            "微信公众号客服", str(result.get("msgid") or result.get("msg_id") or ""),
        )
        return result

    scheduled_messages = ScheduledMessageStore(config.state_dir, send_scheduled_message)

    def latest_broadcast_conversations() -> dict[str, dict]:
        latest: dict[str, dict] = {}
        for conversation in service_inbox.list_conversations(limit=1000):
            follower_id = str(conversation.get("follower_id") or "").strip()
            if not follower_id:
                continue
            previous = latest.get(follower_id)
            if previous is None or conversation.get("last_customer_message_at", "") > previous.get("last_customer_message_at", ""):
                latest[follower_id] = conversation
        return latest

    local_broadcast_mode = os.environ.get("G4W_BROADCAST_SEND_MODE", "").strip().lower() == "local"
    local_delivery_log = Path(config.state_dir) / "scheduled-posts-local-deliveries.jsonl"
    local_delivery_lock = threading.Lock()

    def send_broadcast_text(follower_id: str, content: str) -> dict:
        conversation = latest_broadcast_conversations().get(follower_id)
        if conversation is None:
            raise RuntimeError("找不到该用户的微信公众号会话，无法发送预约通知。")
        if len(content.encode("utf-8")) > 2048:
            raise RuntimeError("通知内容超过微信公众号客服文本消息的 2048 字节限制。")
        if local_broadcast_mode:
            result = {"errcode": 0, "errmsg": "ok", "mode": "local"}
            record = {
                "user_id": follower_id,
                "content": content,
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "sent",
            }
            with local_delivery_lock, local_delivery_log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            return result
        status = official_account_customer_service.reply_status(
            conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
        )
        if not status["available"]:
            raise RuntimeError(status["reason"])
        return official_account_customer_service.send_text(follower_id, content)

    scheduled_posts = ScheduledPosts(config.state_dir, send_broadcast_text)
    # The old broadcast routes remain compatible with existing console clients.
    broadcast_scheduler = scheduled_posts

    def prepare_broadcast_payload(payload: dict) -> dict:
        payload = broadcast_scheduler.preview(payload)
        if len(payload["content"].encode("utf-8")) > 2048:
            raise ValueError("通知内容不能超过微信公众号客服文本消息的 2048 字节限制。")
        users = latest_broadcast_conversations()
        normalized_recipients = []
        seen = set()
        for recipient in payload["recipients"]:
            if isinstance(recipient, str):
                follower_id = recipient.strip()
            elif isinstance(recipient, dict):
                follower_id = str(recipient.get("id", recipient.get("user_id", ""))).strip()
            else:
                follower_id = ""
            if not follower_id or follower_id in seen:
                continue
            conversation = users.get(follower_id)
            if conversation is None:
                raise ValueError("所选用户没有可用的微信公众号服务台会话，请刷新用户列表。")
            if not local_broadcast_mode:
                status = official_account_customer_service.reply_status(
                    conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
                )
                if not status["available"]:
                    raise ValueError(f"用户 {follower_id} 当前不可发送：{status['reason']}")
                expiry = datetime.fromisoformat(status["window_expires_at"].replace("Z", "+00:00")).timestamp()
                if float(payload["send_at"]) > expiry:
                    raise ValueError(f"用户 {follower_id} 的 48 小时客服发送窗口会在计划发送前结束。")
            normalized_recipients.append({"id": follower_id, "name": follower_id})
            seen.add(follower_id)
        if not normalized_recipients:
            raise ValueError("请至少选择一位有效的目标用户。")
        return {**payload, "recipients": normalized_recipients}

    lead_capture = LeadCaptureStore(config.state_dir)
    service_orders = ServiceOrderStore(config.state_dir)
    keyword_replies = KeywordReplyStore(config.state_dir)
    faq_manager = FAQManagerStore(config.state_dir, keyword_replies)
    resources = ResourcePickupStore(config.state_dir)
    coupons = CouponRedemptionStore(config.state_dir)
    reader_polls = ReaderPollStore(config.state_dir)
    reader_poll_conversation = ReaderPollConversation(reader_polls)
    conversation_surveys = SurveyStore(config.state_dir)
    conversation_surveys.ensure_sample_survey()
    survey_conversation = SurveyConversation(conversation_surveys)

    @asynccontextmanager
    async def lifespan(_):
        runtime.start()
        async def dispatch_broadcasts() -> None:
            while True:
                try:
                    await asyncio.to_thread(broadcast_scheduler.dispatch_due)
                except Exception:
                    logging.getLogger(__name__).exception("预约通知调度失败。")
                try:
                    await asyncio.to_thread(scheduled_messages.dispatch_due)
                except Exception:
                    logging.getLogger(__name__).exception("会话预约消息调度失败。")
                await asyncio.sleep(1)

        broadcast_worker = asyncio.create_task(dispatch_broadcasts())
        try:
            yield
        finally:
            broadcast_worker.cancel()
            await asyncio.gather(broadcast_worker, return_exceptions=True)
            await runtime.stop()

    app = FastAPI(title="G4W Local Console", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runtime = runtime
    app.state.channels = registry
    app.state.service_menu = service_menu
    app.state.rich_menus = rich_menus
    app.state.appointments = appointments
    app.state.customer_feedback = customer_feedback
    app.state.feedback_conversation = feedback_conversation
    app.state.lead_capture = lead_capture
    app.state.faq_catalog = faq_catalog
    app.state.handoffs = handoffs
    app.state.service_inbox = service_inbox
    app.state.message_bookmarks = message_bookmarks
    app.state.conversation_drafts = conversation_drafts
    app.state.conversation_labels = conversation_labels
    app.state.reply_snippets = reply_snippets
    app.state.official_account_menu = official_account_menu
    app.state.broadcast_scheduler = broadcast_scheduler
    app.state.scheduled_posts = scheduled_posts
    app.state.scheduled_messages = scheduled_messages
    app.state.scheduled_posts_send_mode = "local" if local_broadcast_mode else "wechat"
    app.state.service_orders = service_orders
    app.state.faq_manager = faq_manager
    app.state.resources = resources
    app.state.reader_polls = reader_polls
    app.state.conversation_surveys = conversation_surveys
    app.state.coupons = coupons
    if not access_token:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def protect_browser(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(ValueError)
    async def invalid_request(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        detail = [{key: issue[key] for key in ("loc", "msg", "type")} for issue in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(KeyError)
    async def not_found(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    async def require_web(request: Request):
        if not access_token:
            return
        scheme, _, candidate = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(candidate.encode(), access_token.encode()):
            raise HTTPException(401, detail="A valid console access token is required.", headers={"WWW-Authenticate": "Bearer"})

    async def require_webhook(request: Request):
        if not webhook.enabled:
            raise HTTPException(404, detail="Webhook integration is disabled.")
        if not webhook.authenticated(request.headers.get("authorization", "")):
            raise HTTPException(401, detail="A valid webhook token is required.", headers={"WWW-Authenticate": "Bearer"})

    web_access = [Depends(require_web)]
    webhook_access = [Depends(require_webhook)]

    @app.get("/")
    async def index():
        return FileResponse(ASSETS / "index.html")

    @app.get("/surveys")
    async def conversation_surveys_page():
        return FileResponse(ASSETS / "surveys.html")

    @app.get("/keyword-replies")
    async def keyword_replies_page():
        return FileResponse(ASSETS / "keyword-replies.html")

    @app.get("/reply-snippets")
    async def reply_snippets_page():
        return FileResponse(ASSETS / "reply-snippets.html")

    @app.get("/faq-manager")
    async def faq_manager_page():
        return FileResponse(ASSETS / "keyword-replies.html")

    @app.get("/rich-menus")
    async def rich_menus_page():
        return FileResponse(ASSETS / "rich-menus.html")

    @app.get("/scheduled-posts")
    async def scheduled_posts_page():
        return FileResponse(ASSETS / "scheduled-posts.html")

    @app.get("/conversation-search")
    async def conversation_search_page():
        return FileResponse(ASSETS / "conversation-search.html")

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in {
            "console.css", "console.js", "icon.svg", "reader-poll.css", "reader-poll.js",
            "coupon.css", "coupon.js", "coupon-redemption.js", "surveys.css", "surveys.js",
            "keyword-replies.css", "keyword-replies.js", "rich-menus.css", "rich-menus.js",
            "scheduled-posts.css", "scheduled-posts.js",
            "conversation-search.css", "conversation-search.js",
            "reply-snippets.css", "reply-snippets.js",
        }:
            raise HTTPException(404)
        return FileResponse(ASSETS / name)

    @app.get("/reader-polls/{poll_id}")
    async def reader_poll_page(poll_id: str):
        return FileResponse(ASSETS / "reader-poll.html")

    @app.get("/coupons/{coupon_id}")
    async def coupon_page(coupon_id: str):
        return FileResponse(ASSETS / "coupon.html")

    @app.get("/coupon-redemption")
    async def coupon_redemption_page():
        return FileResponse(ASSETS / "coupon-redemption.html")

    def coupon_entry_url(request: Request, coupon_id: str, ticket: str) -> str:
        if access_token and not coupon_public_base_url:
            raise HTTPException(
                503,
                detail="优惠券链接尚未配置可信站点地址，请由管理员设置 G4W_PUBLIC_BASE_URL。",
            )
        base_url = coupon_public_base_url or str(request.base_url).rstrip("/")
        path = request.url_for("coupon_page", coupon_id=coupon_id).path
        return f"{base_url}{path}?{urllib.parse.urlencode({'ticket': ticket})}"

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/info")
    async def info():
        return {"token_required": bool(access_token), "mode": "model" if runtime.responder else "offline"}

    @app.get("/api/coupons", dependencies=web_access)
    async def list_coupons():
        return coupons.summary()

    @app.post("/api/coupons", status_code=201, dependencies=web_access)
    async def create_coupon(body: CouponCampaignInput):
        return coupons.create_campaign(
            body.name, body.keyword, body.valid_from, body.valid_until, body.instructions,
        )

    @app.get("/api/coupons/{coupon_id}/detail")
    async def coupon_detail(coupon_id: str, ticket: str = Query(default="", max_length=4096)):
        if not ticket:
            raise HTTPException(403, detail="请从微信领取链接打开此券，链接缺少个人凭据。")
        try:
            return coupons.get_coupon(coupon_id, ticket)
        except (KeyError, ValueError) as exc:
            raise HTTPException(403, detail="此券不属于当前链接，无法查看。") from exc

    @app.get("/api/coupons/{coupon_id}/qr.svg")
    async def coupon_qr(request: Request, coupon_id: str, ticket: str = Query(default="", max_length=4096)):
        if not ticket:
            raise HTTPException(403, detail="券码链接缺少个人凭据。")
        try:
            coupons.get_coupon(coupon_id, ticket)
        except (KeyError, ValueError) as exc:
            raise HTTPException(403, detail="此券不属于当前链接，无法生成券码。") from exc
        try:
            import qrcode
            from qrcode.image.svg import SvgPathImage
        except ImportError as exc:
            raise HTTPException(503, detail="二维码组件未安装，请按项目依赖重新安装。") from exc
        target = coupon_entry_url(request, coupon_id, ticket)
        code = qrcode.make(target, image_factory=SvgPathImage, box_size=8, border=4)
        output = io.BytesIO()
        code.save(output)
        return Response(output.getvalue(), media_type="image/svg+xml; charset=utf-8")

    @app.post("/api/coupons/redeem", dependencies=web_access)
    async def redeem_coupon(body: CouponRedeemInput):
        return coupons.redeem(body.ticket)

    @app.get("/api/service-menu", dependencies=web_access)
    async def get_service_menu():
        menu = service_menu.get_menu()
        return {"menu": menu, "published": menu is not None}

    @app.put("/api/service-menu", dependencies=web_access)
    async def publish_service_menu(request: Request):
        try:
            menu = await request.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(400, detail="Menu body must be valid JSON.") from exc
        if not isinstance(menu, dict):
            raise HTTPException(400, detail="Menu body must be a JSON object.")
        return {"menu": service_menu.publish(menu), "published": True}

    def rich_menu_status() -> dict:
        state = rich_menus.get_state()
        return {
            "menu": state["draft"],
            "published_menu": state["published"],
            "published_at": state["published_at"],
            "wechat_synced": state["wechat_synced"],
        }

    @app.get("/api/rich-menus", dependencies=web_access)
    async def get_rich_menus():
        return rich_menu_status()

    @app.put("/api/rich-menus", dependencies=web_access)
    async def save_rich_menus(request: Request):
        try:
            menu = await request.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(400, detail="菜单内容必须是有效的 JSON。") from exc
        rich_menus.save_draft(menu)
        return rich_menu_status()

    @app.post("/api/rich-menus/publish", dependencies=web_access)
    async def publish_rich_menus():
        menu = rich_menus.get_state()["draft"]
        if not menu["buttons"]:
            raise HTTPException(400, detail="请先保存至少一个菜单项，再发布菜单。")
        try:
            if official_account_menu.configured:
                payload = rich_menus.wechat_payload(menu)
                await asyncio.to_thread(official_account_menu.create_menu, payload)
                rich_menus.publish(menu, wechat_synced=True)
            else:
                rich_menus.publish(menu, wechat_synced=False)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(502, detail=str(exc)) from exc
        return rich_menu_status()

    @app.get("/api/reader-polls", dependencies=web_access)
    async def list_reader_polls():
        return {"polls": reader_polls.list_polls()}

    @app.post("/api/reader-polls", status_code=201, dependencies=web_access)
    async def create_reader_poll(body: ReaderPollInput):
        return reader_polls.create_poll(body.title, body.keyword, body.options, body.deadline)

    @app.put("/api/reader-polls/{poll_id}", dependencies=web_access)
    async def update_reader_poll(poll_id: str, body: ReaderPollInput):
        return reader_polls.update_poll(poll_id, body.title, body.keyword, body.options, body.deadline)

    @app.post("/api/reader-polls/{poll_id}/publish", dependencies=web_access)
    async def publish_reader_poll(poll_id: str):
        return reader_polls.publish(poll_id)

    @app.post("/api/reader-polls/{poll_id}/close", dependencies=web_access)
    async def close_reader_poll(poll_id: str):
        return reader_polls.close(poll_id)

    @app.get("/api/reader-polls/{poll_id}/results", dependencies=web_access)
    async def reader_poll_results(poll_id: str):
        return reader_polls.results(poll_id)

    @app.get("/api/reader-polls/{poll_id}/export.csv", dependencies=web_access)
    async def export_reader_poll(poll_id: str):
        result = reader_polls.results(poll_id)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["投票标题", "关键词", "截止时间", "选项", "票数", "占比"])
        total = result["total"]

        def safe_cell(value: str) -> str:
            return "'" + value if value.startswith(("=", "+", "-", "@")) else value

        for option in result["options"]:
            text = safe_cell(option["text"])
            writer.writerow([
                safe_cell(result["poll"]["title"]), safe_cell(result["poll"]["keyword"]),
                safe_cell(result["poll"]["deadline"]),
                text, option["votes"], f"{option['votes'] / total:.1%}" if total else "0%",
            ])
        return Response(
            "\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=reader-poll-{poll_id}.csv"},
        )

    @app.get("/api/reader-polls/{poll_id}/public")
    async def public_reader_poll(poll_id: str, ticket: str = Query(default="", max_length=128)):
        return reader_polls.public_view(poll_id, ticket)

    @app.post("/api/reader-polls/{poll_id}/vote")
    async def vote_reader_poll(poll_id: str, body: ReaderPollVoteInput):
        return reader_polls.vote(poll_id, body.ticket, body.option_id)

    @app.get("/api/conversation-surveys", dependencies=web_access)
    async def list_conversation_surveys():
        return {"surveys": conversation_surveys.list_surveys()}

    @app.post("/api/conversation-surveys", status_code=201, dependencies=web_access)
    async def create_conversation_survey(body: ConversationSurveyInput):
        questions = [question.model_dump() for question in body.questions]
        return conversation_surveys.create_survey(body.title, body.keyword, questions)

    @app.put("/api/conversation-surveys/{survey_id}", dependencies=web_access)
    async def update_conversation_survey(survey_id: str, body: ConversationSurveyInput):
        questions = [question.model_dump() for question in body.questions]
        return conversation_surveys.update_survey(survey_id, body.title, body.keyword, questions)

    @app.post("/api/conversation-surveys/{survey_id}/publish", dependencies=web_access)
    async def publish_conversation_survey(survey_id: str):
        return conversation_surveys.publish(survey_id)

    @app.get("/api/conversation-surveys/{survey_id}/results", dependencies=web_access)
    async def conversation_survey_results(survey_id: str):
        return conversation_surveys.results(survey_id)

    @app.get("/api/conversation-surveys/{survey_id}/export.csv", dependencies=web_access)
    async def export_conversation_survey(survey_id: str):
        survey, rows = conversation_surveys.export_csv_rows(survey_id)
        headers = survey.get("csv_headers", [])
        output = io.StringIO(newline="")
        writer = csv.writer(output)

        def safe_cell(value) -> str:
            text = str(value if value is not None else "")
            return "'" + text if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")) else text

        writer.writerow([safe_cell(header) for header in headers])
        for row in rows:
            writer.writerow([safe_cell(row.get(header, "")) for header in headers])
        return Response(
            "\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=conversation-survey-{survey_id}.csv"},
        )

    @app.get("/api/appointments/settings", dependencies=web_access)
    async def get_appointment_settings():
        return appointments.get_settings()

    @app.put("/api/appointments/settings", dependencies=web_access)
    async def put_appointment_settings(request: Request):
        try:
            settings = await request.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(400, detail="Appointment settings must be valid JSON.") from exc
        if not isinstance(settings, dict):
            raise HTTPException(400, detail="Appointment settings must be a JSON object.")
        return appointments.update_settings(settings)

    @app.get("/api/appointments", dependencies=web_access)
    async def list_appointments(status: str | None = Query(default=None, max_length=20)):
        return {"appointments": appointments.list_appointments(status)}

    @app.post("/api/appointments/{appointment_id}/confirm", dependencies=web_access)
    async def confirm_appointment(appointment_id: str):
        return appointments.confirm_booking(appointment_id)

    @app.post("/api/appointments/{appointment_id}/cancel", dependencies=web_access)
    async def cancel_appointment(appointment_id: str):
        return appointments.cancel_booking(appointment_id)

    @app.get("/api/resources", dependencies=web_access)
    async def list_resources():
        return {"resources": resources.list_resources()}

    @app.post("/api/resources", status_code=201, dependencies=web_access)
    async def create_resource(body: ResourceInput):
        return resources.create_link(body.name, body.description, body.keyword, body.download_url)

    @app.post("/api/resources/upload", status_code=201, dependencies=web_access)
    async def upload_resource(
        request: Request,
        name: str = Query(min_length=1, max_length=120),
        description: str = Query(default="", max_length=2000),
        keyword: str = Query(min_length=1, max_length=80),
    ):
        file_name = urllib.parse.unquote(request.headers.get("x-file-name", ""))
        content = await request.body()
        return resources.create_upload(name, description, keyword, file_name, content)

    @app.post("/api/resources/{resource_id}/publish", dependencies=web_access)
    async def publish_resource(resource_id: str):
        return resources.publish(resource_id)

    @app.post("/api/resources/{resource_id}/unpublish", dependencies=web_access)
    async def unpublish_resource(resource_id: str):
        return resources.unpublish(resource_id)

    @app.get("/resource-pickup/files/{resource_id}")
    async def download_resource(resource_id: str):
        resource = resources.get_active_resource(resource_id)
        if not resource or resource.get("delivery_type") != "file":
            raise HTTPException(404, detail="资料不存在或已下架。")
        try:
            path = resources.file_path(resource)
        except FileNotFoundError as exc:
            raise HTTPException(404, detail="资料文件不存在。") from exc
        return FileResponse(path, filename=resource["file_name"])

    @app.get("/api/service-orders", dependencies=web_access)
    async def list_service_orders():
        return {"orders": service_orders.list_orders()}

    @app.post("/api/service-orders", status_code=201, dependencies=web_access)
    async def create_service_order(body: ServiceOrderInput):
        return service_orders.create_order(body.model_dump())

    @app.put("/api/service-orders/{order_id}", dependencies=web_access)
    async def update_service_order(order_id: str, body: ServiceOrderInput):
        return service_orders.update_order(order_id, body.model_dump())

    @app.post("/api/service-orders/{order_id}/milestones", dependencies=web_access)
    async def add_service_order_milestone(order_id: str, body: ServiceOrderMilestoneInput):
        return service_orders.add_milestone(order_id, body.model_dump())

    @app.get("/api/customer-feedback", dependencies=web_access)
    async def list_customer_feedback(
        start_date: str | None = Query(default=None, alias="from", max_length=10),
        end_date: str | None = Query(default=None, alias="to", max_length=10),
        score: int | None = Query(default=None, ge=1, le=5),
        status: str | None = Query(default=None, max_length=20),
        follower_id: str | None = Query(default=None, max_length=200),
    ):
        feedback = customer_feedback.list_feedback(
            start_date=start_date, end_date=end_date, score=score, status=status,
        )
        if follower_id:
            feedback = [item for item in feedback if item["follower_id"] == follower_id]
        for item in feedback:
            item["customer_id"] = item["follower_id"]
            item["customer_url"] = "/?customer=" + urllib.parse.quote(item["follower_id"], safe="") + "#lead-capture-panel"
        distribution = customer_feedback.distribution(start_date=start_date, end_date=end_date)
        distribution["total"] = sum(distribution.values())
        return {"feedback": feedback, "distribution": distribution}

    @app.get("/api/customer-feedback/settings", dependencies=web_access)
    async def get_customer_feedback_settings():
        return {"settings": customer_feedback.get_settings()}

    @app.put("/api/customer-feedback/settings", dependencies=web_access)
    async def put_customer_feedback_settings(body: CustomerFeedbackSettingsInput):
        return {"settings": customer_feedback.update_settings(body.model_dump())}

    @app.patch("/api/customer-feedback/{feedback_id}", dependencies=web_access)
    async def update_customer_feedback(feedback_id: str, body: CustomerFeedbackUpdateInput):
        values = body.model_dump(exclude_unset=True)
        status = values.pop("follow_up_status", None) or values.pop("status", None)
        if status is None:
            raise HTTPException(422, detail="A follow-up status is required.")
        feedback = customer_feedback.update_follow_up(feedback_id, status, values.get("internal_note", ""))
        feedback["customer_id"] = feedback["follower_id"]
        feedback["customer_url"] = "/?customer=" + urllib.parse.quote(feedback["follower_id"], safe="") + "#lead-capture-panel"
        return {"feedback": feedback}

    @app.get("/api/customer-feedback.csv", dependencies=web_access)
    async def export_customer_feedback(
        start_date: str | None = Query(default=None, alias="from", max_length=10),
        end_date: str | None = Query(default=None, alias="to", max_length=10),
        score: int | None = Query(default=None, ge=1, le=5),
        status: str | None = Query(default=None, max_length=20),
        follower_id: str | None = Query(default=None, max_length=200),
    ):
        entries = customer_feedback.list_feedback(
            start_date=start_date, end_date=end_date, score=score, status=status,
        )
        if follower_id:
            entries = [item for item in entries if item["follower_id"] == follower_id]
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["feedback_id", "follower_id", "score", "comment", "created_at", "follow_up_status", "internal_note"])
        for item in entries:
            writer.writerow([
                item.get("id", ""), item.get("follower_id", ""), item.get("score", ""),
                item.get("comment", ""), item.get("created_at", ""),
                item.get("follow_up_status", ""), item.get("internal_note", ""),
            ])
        content = "\ufeff" + output.getvalue()
        return Response(
            content, media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=customer-feedback.csv"},
        )

    def service_inbox_capability() -> dict:
        return official_account_customer_service.capability_status()

    def service_inbox_view(conversation: dict) -> dict:
        return _service_inbox_view(
            conversation,
            official_account_customer_service,
            conversation_labels.labels_for_conversation(str(conversation.get("id") or "")),
        )

    def service_inbox_draft_view(conversation: dict, draft_ids: set[str]) -> dict:
        result = service_inbox_view(conversation)
        result["has_draft"] = str(conversation.get("id") or "") in draft_ids
        return result

    @app.get("/api/conversation-labels", dependencies=web_access)
    async def list_conversation_labels():
        return {"labels": conversation_labels.list_labels()}

    @app.post("/api/message-bookmarks", status_code=201, dependencies=web_access)
    async def create_message_bookmark(body: MessageBookmarkInput):
        try:
            return message_bookmarks.create(
                body.conversation_id, body.message_index, body.tags, note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/message-bookmarks", dependencies=web_access)
    async def list_message_bookmarks(
        tag: list[str] = Query(default=[]),
        tags: list[str] = Query(default=[]),
        conversation_id: str | None = Query(default=None, max_length=200),
        sender: str | None = Query(default=None, max_length=200),
        start_time: str | None = Query(default=None, max_length=64),
        end_time: str | None = Query(default=None, max_length=64),
    ):
        try:
            bookmarks = message_bookmarks.list(
                tags=[*tag, *tags],
                conversation_id=conversation_id,
                sender=sender,
                start_time=start_time,
                end_time=end_time,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "bookmarks": bookmarks,
            "message": "" if bookmarks else "没有找到匹配收藏。请检查会话、发送者和时间范围。",
        }

    @app.get("/api/message-bookmarks/{bookmark_id}/context", dependencies=web_access)
    async def get_message_bookmark_context(
        bookmark_id: str,
        window: int = Query(default=5, ge=0, le=100),
    ):
        try:
            return message_bookmarks.context(bookmark_id, window=window)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.put("/api/message-bookmarks/{bookmark_id}", dependencies=web_access)
    async def update_message_bookmark_tags(bookmark_id: str, body: MessageBookmarkTagsInput):
        try:
            return message_bookmarks.update(
                bookmark_id, tags=body.tags, note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/api/message-bookmarks/{bookmark_id}", status_code=204, dependencies=web_access)
    async def delete_message_bookmark(bookmark_id: str):
        try:
            message_bookmarks.delete(bookmark_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(status_code=204)

    @app.post("/api/conversation-labels", status_code=201, dependencies=web_access)
    async def create_conversation_label(body: ConversationLabelInput):
        return {"label": conversation_labels.create_label(body.name, body.color)}

    @app.put("/api/conversation-labels/{label_id}", dependencies=web_access)
    async def update_conversation_label(label_id: str, body: ConversationLabelUpdateInput):
        return {"label": conversation_labels.update_label(label_id, **body.model_dump(exclude_unset=True))}

    @app.delete("/api/conversation-labels/{label_id}", dependencies=web_access)
    async def delete_conversation_label(label_id: str):
        return {"label": conversation_labels.delete_label(label_id)}

    @app.get("/api/reply-snippets", dependencies=web_access)
    async def list_reply_snippets(
        q: str = Query(default="", max_length=120),
        category_id: str | None = Query(default=None, max_length=200),
    ):
        return reply_snippets.list_items(q, category_id)

    @app.post("/api/reply-snippets/preview", dependencies=web_access)
    async def preview_reply_snippet(body: ReplySnippetPreviewInput):
        return reply_snippets.fill_placeholders(body.content, body.values)

    @app.post("/api/reply-snippets/categories", status_code=201, dependencies=web_access)
    async def create_reply_snippet_category(body: ReplySnippetCategoryInput):
        return {"category": reply_snippets.create_category(body.name)}

    @app.put("/api/reply-snippets/categories/{category_id}", dependencies=web_access)
    async def update_reply_snippet_category(category_id: str, body: ReplySnippetCategoryInput):
        return {"category": reply_snippets.update_category(category_id, body.name)}

    @app.delete("/api/reply-snippets/categories/{category_id}", status_code=204, dependencies=web_access)
    async def delete_reply_snippet_category(category_id: str):
        reply_snippets.delete_category(category_id)
        return Response(status_code=204)

    @app.post("/api/reply-snippets", status_code=201, dependencies=web_access)
    async def create_reply_snippet(body: ReplySnippetInput):
        return {"snippet": reply_snippets.create_snippet(body.title, body.category_id, body.content)}

    @app.post("/api/reply-snippets/order", dependencies=web_access)
    async def reorder_reply_snippets(body: ReplySnippetOrderInput):
        return {"snippets": reply_snippets.reorder_snippets(body.snippet_ids)}

    @app.put("/api/reply-snippets/{snippet_id}", dependencies=web_access)
    async def update_reply_snippet(snippet_id: str, body: ReplySnippetInput):
        return {"snippet": reply_snippets.update_snippet(
            snippet_id,
            title=body.title,
            category_id=body.category_id,
            content=body.content,
        )}

    @app.delete("/api/reply-snippets/{snippet_id}", status_code=204, dependencies=web_access)
    async def delete_reply_snippet(snippet_id: str):
        reply_snippets.delete_snippet(snippet_id)
        return Response(status_code=204)

    @app.get("/api/service-inbox", dependencies=web_access)
    async def list_service_inbox(
        status: str | None = Query(default=None, max_length=20),
        start_date: str | None = Query(default=None, max_length=64),
        end_date: str | None = Query(default=None, max_length=64),
        follow_up_status: str | None = Query(default=None, max_length=20),
        follow_up_due: Literal["due", "scheduled"] | None = Query(default=None),
        label_id: list[str] = Query(default=[]),
        pinned: bool | None = Query(default=None),
        read_status: Literal["all", "read", "unread"] | None = Query(default=None),
        sort_by: Literal["activity", "unanswered"] = "activity",
        unanswered_over_hours: int | None = Query(default=None, ge=1),
        has_draft: bool | None = Query(default=None),
        operator: str = Query(default="控制台客服", min_length=1, max_length=120),
    ):
        conversations = service_inbox.list_conversations(
            status=status,
            follow_up_status=follow_up_status,
            follow_up_due=follow_up_due,
            pinned=pinned,
            unread=True if read_status == "unread" else False if read_status == "read" else None,
            sort_by=sort_by,
            unanswered_over_hours=unanswered_over_hours,
            created_at_start=start_date,
            created_at_end=end_date,
        )
        conversations = conversation_labels.filter_conversations(conversations, label_id)
        pinned_conversations = conversation_labels.filter_conversations(
            service_inbox.list_conversations(
                status=status,
                follow_up_status=follow_up_status,
                follow_up_due=follow_up_due,
                pinned=True,
                unread=True if read_status == "unread" else False if read_status == "read" else None,
                sort_by=sort_by,
                unanswered_over_hours=unanswered_over_hours,
                created_at_start=start_date,
                created_at_end=end_date,
            ),
            label_id,
        )
        draft_ids = {
            str(draft.get("conversation_id") or "")
            for draft in conversation_drafts.list_for_operator(operator)
        }
        if has_draft is not None:
            conversations = [
                item for item in conversations
                if (str(item.get("id") or "") in draft_ids) is has_draft
            ]
            pinned_conversations = [
                item for item in pinned_conversations
                if (str(item.get("id") or "") in draft_ids) is has_draft
            ]
        return {
            "conversations": [
                service_inbox_draft_view(conversation, draft_ids)
                for conversation in conversations
            ],
            "pinned_conversations": [
                service_inbox_draft_view(conversation, draft_ids)
                for conversation in pinned_conversations
            ],
            "unread_count": service_inbox.unread_count(),
            "capability": service_inbox_capability(),
        }

    @app.get("/api/service-inbox/export.csv", dependencies=web_access)
    async def export_service_inbox_conversations(
        status: str | None = Query(default=None, max_length=20),
        start_date: str | None = Query(default=None, max_length=64),
        end_date: str | None = Query(default=None, max_length=64),
    ):
        try:
            conversations = service_inbox.filter_conversations(
                status=status,
                created_at_start=start_date,
                created_at_end=end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not conversations:
            raise HTTPException(status_code=404, detail="没有符合筛选条件的会话。")

        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "会话ID", "微信用户标识", "所属平台", "会话状态", "创建时间",
            "最近活动时间", "消息数量", "消息记录",
        ])

        def safe_cell(value) -> str:
            text = str(value if value is not None else "")
            return "'" + text if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")) else text

        status_names = {"pending": "待处理", "active": "处理中", "closed": "已关闭"}
        for conversation in conversations:
            messages = conversation.get("messages", [])
            if not isinstance(messages, list):
                messages = []
            transcript = []
            for message in messages:
                if not isinstance(message, dict):
                    continue
                role = str(message.get("role", "")).strip().lower()
                if role == "customer":
                    sender = "客户"
                elif role == "operator":
                    operator = str(message.get("operator", "")).strip()
                    sender = f"客服（{operator}）" if operator else "客服"
                else:
                    sender = "其他"
                timestamp = str(message.get("created_at", "") or "")
                text = str(message.get("text", "") or "")
                transcript.append(f"[{timestamp}] {sender}：{text}" if timestamp else f"{sender}：{text}")

            writer.writerow([
                safe_cell(conversation.get("id", "")),
                safe_cell(conversation.get("follower_id", "")),
                safe_cell(conversation.get("platform", "")),
                safe_cell(status_names.get(conversation.get("status"), conversation.get("status", ""))),
                safe_cell(conversation.get("created_at", "")),
                safe_cell(conversation.get("last_message_at", "")),
                len(messages),
                safe_cell("\n".join(transcript)),
            ])

        return Response(
            "\ufeff" + output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=service-inbox.csv"},
        )

    @app.get("/api/conversation-drafts", dependencies=web_access)
    async def list_conversation_drafts(
        operator: str = Query(default="控制台客服", min_length=1, max_length=120),
    ):
        drafts = []
        for draft in conversation_drafts.list_for_operator(operator):
            conversation = service_inbox.get_conversation(str(draft.get("conversation_id") or ""))
            conversation_name = ""
            if conversation is not None:
                conversation_name = (
                    conversation.get("display_name")
                    or conversation.get("nickname")
                    or conversation.get("follower_id")
                    or ""
                )
            drafts.append({**draft, "conversation_name": conversation_name})
        return {"drafts": drafts}

    @app.get("/api/service-inbox/{conversation_id}/draft", dependencies=web_access)
    async def get_service_inbox_draft(
        conversation_id: str,
        operator: str = Query(default="控制台客服", min_length=1, max_length=120),
    ):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        return {"draft": conversation_drafts.get(operator, conversation_id)}

    @app.put("/api/service-inbox/{conversation_id}/draft", dependencies=web_access)
    async def save_service_inbox_draft(
        conversation_id: str,
        body: ServiceInboxDraftInput,
        operator: str = Query(default="控制台客服", min_length=1, max_length=120),
    ):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        text_length = len(body.text.encode("utf-16-le")) // 2
        end = min(body.selection_end, text_length)
        start = min(body.selection_start, text_length)
        draft = conversation_drafts.save(
            operator, conversation_id, body.text, start, end,
        )
        return {"draft": draft}

    @app.delete("/api/service-inbox/{conversation_id}/draft", status_code=204, dependencies=web_access)
    async def clear_service_inbox_draft(
        conversation_id: str,
        operator: str = Query(default="控制台客服", min_length=1, max_length=120),
    ):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        conversation_drafts.clear(operator, conversation_id)
        return Response(status_code=204)

    def summarize_activity_for_api(conversation_id: str, start_date: str, end_date: str) -> dict:
        normalized_conversation_id = conversation_id.strip()
        if not normalized_conversation_id:
            raise HTTPException(status_code=422, detail="conversation_id 不能为空。")
        if service_inbox.get_conversation(normalized_conversation_id) is None:
            raise HTTPException(status_code=404, detail=f"未找到咨询：{normalized_conversation_id}")
        try:
            summary = summarize_conversation_activity(
                service_inbox.list_all_conversations(),
                normalized_conversation_id,
                start_date,
                end_date,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        summary["message"] = (
            "" if summary["total_messages"] else "该会话在指定日期范围内没有消息。"
        )
        return summary

    @app.get("/api/conversation-activity", dependencies=web_access)
    async def conversation_activity(
        conversation_id: str = Query(min_length=1, max_length=128),
        start_date: str = Query(min_length=10, max_length=10),
        end_date: str = Query(min_length=10, max_length=10),
    ):
        return summarize_activity_for_api(conversation_id, start_date, end_date)

    @app.get("/api/conversation-activity/export.csv", dependencies=web_access)
    async def export_conversation_activity(
        conversation_id: str = Query(min_length=1, max_length=128),
        start_date: str = Query(min_length=10, max_length=10),
        end_date: str = Query(min_length=10, max_length=10),
    ):
        summary = summarize_activity_for_api(conversation_id, start_date, end_date)
        return Response(
            "\ufeff" + _serialize_conversation_activity_csv(summary),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=conversation-activity.csv"},
        )

    @app.get("/api/conversation-search", dependencies=web_access)
    async def search_service_conversation_messages(
        q: str = Query(default="", max_length=200),
        contact: str | None = Query(default=None, max_length=200, description="联系人微信标识或姓名"),
        conversation: str | None = Query(default=None, max_length=200, description="会话标识"),
        sender: str | None = Query(default=None, max_length=200, description="发送者"),
        start_time: str | None = Query(default=None, max_length=64, description="起始时间：YYYY-MM-DD 或 ISO 日期时间"),
        end_time: str | None = Query(default=None, max_length=64, description="结束时间：YYYY-MM-DD 或 ISO 日期时间"),
        context_window: int = Query(default=5, ge=0, le=100),
        context_before: int | None = Query(default=None, ge=0, le=100),
        context_after: int | None = Query(default=None, ge=0, le=100),
        limit: int = Query(default=100, ge=1, le=200),
    ):
        normalized_contact = contact.strip() if contact else ""
        normalized_conversation = conversation.strip() if conversation else ""
        normalized_sender = sender.strip() if sender else ""
        try:
            results = search_messages(
                service_inbox.list_all_conversations(),
                q.strip(),
                limit,
                contact=normalized_contact or None,
                conversation=normalized_conversation or None,
                sender=normalized_sender or None,
                start_time=start_time,
                end_time=end_time,
                context_window=context_window,
                context_before=context_before,
                context_after=context_after,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "query": q.strip(),
            "contact": normalized_contact,
            "conversation": normalized_conversation,
            "sender": normalized_sender,
            "start_time": start_time or "",
            "end_time": end_time or "",
            "results": results,
            "message": "" if results else "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。",
        }

    @app.get("/api/conversation-search/export", dependencies=web_access)
    async def export_service_conversation_search(
        q: str = Query(default="", max_length=200),
        contact: str | None = Query(default=None, max_length=200, description="联系人微信标识或姓名"),
        conversation: str | None = Query(default=None, max_length=200, description="会话标识"),
        sender: str | None = Query(default=None, max_length=200, description="发送者"),
        start_time: str | None = Query(default=None, max_length=64, description="起始时间：YYYY-MM-DD 或 ISO 日期时间"),
        end_time: str | None = Query(default=None, max_length=64, description="结束时间：YYYY-MM-DD 或 ISO 日期时间"),
        context_window: int = Query(default=5, ge=0, le=100),
        context_before: int | None = Query(default=None, ge=0, le=100),
        context_after: int | None = Query(default=None, ge=0, le=100),
        limit: int = Query(default=100, ge=1, le=200),
        output_format: Literal["markdown", "json"] = Query(default="markdown", alias="format"),
    ):
        normalized_contact = contact.strip() if contact else ""
        normalized_conversation = conversation.strip() if conversation else ""
        normalized_sender = sender.strip() if sender else ""
        try:
            results = search_messages(
                service_inbox.list_all_conversations(),
                q.strip(),
                limit,
                contact=normalized_contact or None,
                conversation=normalized_conversation or None,
                sender=normalized_sender or None,
                start_time=start_time,
                end_time=end_time,
                context_window=context_window,
                context_before=context_before,
                context_after=context_after,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        content = serialize_search_results(results, output_format)
        if output_format == "json":
            content = json.dumps(
                {
                    "query": q.strip(),
                    "contact": normalized_contact,
                    "conversation": normalized_conversation,
                    "sender": normalized_sender,
                    "start_time": start_time or "",
                    "end_time": end_time or "",
                    "results": results,
                    "message": "" if results else "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。",
                },
                ensure_ascii=False,
                indent=2,
            )
        elif not results:
            content = content.replace(
                "没有找到匹配消息。",
                "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。",
            )

        extension = "md" if output_format == "markdown" else "json"
        media_type = "text/markdown" if output_format == "markdown" else "application/json"
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="conversation-search.{extension}"'},
        )

    @app.get("/api/broadcast-users", dependencies=web_access)
    async def list_broadcast_users():
        users = []
        for follower_id, conversation in latest_broadcast_conversations().items():
            status = (
                {"available": True, "reason": "本地发送模式", "window_expires_at": ""}
                if local_broadcast_mode else official_account_customer_service.reply_status(
                    conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
                )
            )
            users.append({
                "id": follower_id,
                "name": follower_id,
                "last_customer_message_at": conversation.get("last_customer_message_at", ""),
                "can_send": status["available"],
                "reason": status["reason"],
                "window_expires_at": status["window_expires_at"],
            })
        users.sort(key=lambda item: item["last_customer_message_at"], reverse=True)
        return {"users": users}

    @app.get("/api/scheduled-posts", dependencies=web_access)
    @app.get("/api/broadcast-schedules", dependencies=web_access)
    async def list_broadcast_schedules():
        return {"schedules": broadcast_scheduler.list_jobs()}

    @app.get("/api/scheduled-posts/{schedule_id}", dependencies=web_access)
    @app.get("/api/broadcast-schedules/{schedule_id}", dependencies=web_access)
    async def get_broadcast_schedule(schedule_id: str):
        return broadcast_scheduler.get(schedule_id)

    @app.post("/api/scheduled-posts/preview", dependencies=web_access)
    @app.post("/api/broadcast-schedules/preview", dependencies=web_access)
    async def preview_broadcast_schedule(body: BroadcastScheduleInput):
        payload = prepare_broadcast_payload(body.model_dump())
        preview = broadcast_scheduler.preview(payload)
        return {
            "preview": {
                "title": preview["title"],
                "content": preview["content"],
                "send_at": preview["send_at"],
            },
            "recipient_count": preview["recipient_count"],
            "recipients": preview["recipients"],
        }

    @app.post("/api/scheduled-posts", status_code=201, dependencies=web_access)
    @app.post("/api/broadcast-schedules", status_code=201, dependencies=web_access)
    async def create_broadcast_schedule(body: BroadcastScheduleInput):
        payload = prepare_broadcast_payload(body.model_dump())
        return broadcast_scheduler.create(payload)

    @app.put("/api/scheduled-posts/{schedule_id}", dependencies=web_access)
    @app.put("/api/broadcast-schedules/{schedule_id}", dependencies=web_access)
    async def update_broadcast_schedule(schedule_id: str, body: BroadcastScheduleInput):
        payload = prepare_broadcast_payload(body.model_dump())
        return broadcast_scheduler.update(schedule_id, payload)

    @app.post("/api/scheduled-posts/{schedule_id}/cancel", dependencies=web_access)
    @app.post("/api/broadcast-schedules/{schedule_id}/cancel", dependencies=web_access)
    async def cancel_broadcast_schedule(schedule_id: str):
        return broadcast_scheduler.cancel(schedule_id)

    @app.post("/api/scheduled-posts/dispatch", dependencies=web_access)
    @app.post("/api/broadcast-schedules/dispatch", dependencies=web_access)
    async def dispatch_broadcast_schedules():
        processed = await asyncio.to_thread(broadcast_scheduler.dispatch_due)
        return {"processed": processed}

    @app.post(
        "/api/service-inbox/{conversation_id}/handoff/preview",
        dependencies=web_access,
    )
    async def preview_service_inbox_handoff(
        conversation_id: str,
        body: ServiceInboxHandoffPreviewInput,
    ):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="未找到指定服务会话。")
        return build_handoff(conversation, body.redact)

    @app.post(
        "/api/service-inbox/{conversation_id}/handoff/export",
        dependencies=web_access,
    )
    async def export_service_inbox_handoff(
        conversation_id: str,
        body: ServiceInboxHandoffExportInput,
    ):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="未找到指定服务会话。")
        handoff = build_handoff(conversation, body.redact)
        if not compare_digest(handoff["digest"], body.digest):
            raise HTTPException(
                status_code=409,
                detail="会话内容已更改，请重新预览后导出。",
            )
        if body.redact:
            filename = "service-handoff.md"
        else:
            safe_conversation_id = re.sub(r"[^A-Za-z0-9._-]", "_", conversation_id)[:80] or "conversation"
            filename = f"service-handoff-{safe_conversation_id}.md"
        return Response(
            content=handoff["markdown"],
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/service-inbox/{conversation_id}/export.md", dependencies=web_access)
    async def export_service_inbox_conversation(
        conversation_id: str,
        start: str | None = Query(default=None, max_length=64),
        end: str | None = Query(default=None, max_length=64),
    ):
        try:
            markdown = service_inbox.export_markdown(conversation_id, start, end)
        except KeyError as exc:
            detail = exc.args[0] if exc.args else str(exc)
            raise HTTPException(status_code=404, detail=str(detail)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        safe_conversation_id = re.sub(r"[^A-Za-z0-9._-]", "_", conversation_id)[:80] or "conversation"
        filename = f"service-conversation-{safe_conversation_id}.md"
        return Response(
            content=markdown,
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/service-inbox/{conversation_id}", dependencies=web_access)
    async def get_service_inbox_conversation(conversation_id: str):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        return {
            "conversation": service_inbox_view(conversation),
            "capability": service_inbox_capability(),
        }

    @app.get(
        "/api/service-inbox/{conversation_id}/messages/{message_id}/context",
        dependencies=web_access,
    )
    async def get_service_inbox_message_context(
        conversation_id: str,
        message_id: str,
        before: int = Query(default=5, ge=0, le=100),
        after: int = Query(default=5, ge=0, le=100),
    ):
        try:
            return service_inbox.get_message_context(
                conversation_id, message_id, before=before, after=after,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="未找到指定咨询或消息。") from exc

    @app.post("/api/service-inbox/{conversation_id}/todos", dependencies=web_access)
    async def extract_service_inbox_conversation_todos(conversation_id: str):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        messages = conversation.get("messages") or []
        if not messages:
            return {"notice": "没有可用于整理的消息。", "items": []}
        return extract_conversation_todos(messages)

    @app.post("/api/service-inbox/{conversation_id}/pin", dependencies=web_access)
    async def pin_service_inbox_conversation(conversation_id: str):
        conversation = service_inbox.set_pinned(conversation_id, True)
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/unpin", dependencies=web_access)
    async def unpin_service_inbox_conversation(conversation_id: str):
        conversation = service_inbox.set_pinned(conversation_id, False)
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/mark-read", dependencies=web_access)
    async def mark_service_inbox_conversation_read(conversation_id: str):
        conversation = service_inbox.set_unread(conversation_id, False)
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/mark-unread", dependencies=web_access)
    async def mark_service_inbox_conversation_unread(conversation_id: str):
        conversation = service_inbox.set_unread(conversation_id, True)
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/labels/{label_id}", dependencies=web_access)
    async def assign_service_inbox_label(conversation_id: str, label_id: str):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        conversation_labels.assign_label(conversation_id, label_id)
        return {"conversation": service_inbox_view(conversation)}

    @app.delete("/api/service-inbox/{conversation_id}/labels/{label_id}", dependencies=web_access)
    async def remove_service_inbox_label(conversation_id: str, label_id: str):
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        conversation_labels.remove_label(conversation_id, label_id)
        return {"conversation": service_inbox_view(conversation)}

    @app.put("/api/service-inbox/{conversation_id}/followup", dependencies=web_access)
    async def update_service_inbox_followup(
        conversation_id: str, body: ServiceInboxFollowUpInput,
    ):
        conversation = service_inbox.update_follow_up(
            conversation_id,
            **body.model_dump(exclude_unset=True),
        )
        return {
            "conversation": service_inbox_view(conversation),
        }

    @app.post("/api/service-inbox/{conversation_id}/claim", dependencies=web_access)
    async def claim_service_inbox_conversation(
        conversation_id: str, body: ServiceInboxClaimInput | None = None,
    ):
        conversation = service_inbox.claim(
            conversation_id, body.operator if body else "控制台客服",
        )
        return {"conversation": service_inbox_view(conversation)}

    @app.patch("/api/service-inbox/{conversation_id}/follow-up", dependencies=web_access)
    async def update_service_inbox_follow_up(
        conversation_id: str, body: ServiceInboxFollowUpInput,
    ):
        conversation = service_inbox.update_follow_up(
            conversation_id,
            **body.model_dump(exclude_unset=True),
        )
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/finish", dependencies=web_access)
    async def finish_service_inbox_conversation(conversation_id: str):
        conversation = service_inbox.finish(conversation_id)
        return {"conversation": service_inbox_view(conversation)}

    @app.post("/api/service-inbox/{conversation_id}/reply", dependencies=web_access)
    async def reply_to_service_inbox_conversation(
        conversation_id: str, body: ServiceInboxReplyInput,
    ):
        reply_text = body.text.strip()
        if not reply_text or any(ord(char) < 32 and char not in "\n\t" for char in reply_text):
            raise HTTPException(422, detail="回复内容不能为空，且不能包含控制字符。")
        if len(reply_text.encode("utf-8")) > 2048:
            raise HTTPException(422, detail="公众号客服文本消息不能超过 2048 字节，请缩短后重试。")
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"未找到咨询：{conversation_id}")
        if conversation.get("status") != "active":
            raise HTTPException(409, detail="请先领取待处理咨询，再发送回复。")
        status = official_account_customer_service.reply_status(
            conversation.get("last_customer_message_at", ""), conversation.get("platform", ""),
        )
        if not status["available"]:
            raise HTTPException(409, detail=status["reason"])
        try:
            result = await asyncio.to_thread(
                official_account_customer_service.send_text,
                conversation["follower_id"], reply_text,
            )
        except RuntimeError as exc:
            raise HTTPException(502, detail=str(exc)) from exc
        conversation_drafts.clear(body.operator, conversation_id)
        updated = service_inbox.record_sent_reply(
            conversation_id, conversation.get("assigned_to") or "控制台客服", reply_text,
            "微信公众号客服", str(result.get("msgid") or result.get("msg_id") or ""),
        )
        return {
            "sent": True,
            "conversation": service_inbox_view(updated),
        }

    def scheduled_message_view(message: dict) -> dict:
        return {
            **message,
            "scheduled_at": datetime.fromtimestamp(
                float(message["send_at"]), timezone.utc,
            ).isoformat(timespec="seconds"),
        }

    def scheduled_message_in_conversation(conversation_id: str, message_id: str) -> dict:
        try:
            message = scheduled_messages.get(message_id)
        except KeyError as exc:
            raise HTTPException(404, detail="未找到预约消息。") from exc
        if message.get("conversation_id") != conversation_id:
            raise HTTPException(404, detail="该预约消息不属于当前会话。")
        return message

    def active_scheduled_message_conversation(conversation_id: str) -> dict:
        conversation = service_inbox.get_conversation(conversation_id)
        if conversation is None:
            raise HTTPException(404, detail="未找到咨询。")
        if conversation.get("status") != "active":
            raise HTTPException(409, detail="请先领取待处理咨询，再创建或编辑预约消息。")
        return conversation

    @app.get("/api/service-inbox/{conversation_id}/scheduled-messages", dependencies=web_access)
    async def list_service_inbox_scheduled_messages(conversation_id: str):
        if service_inbox.get_conversation(conversation_id) is None:
            raise HTTPException(404, detail="未找到咨询。")
        items = scheduled_messages.list_messages(conversation_id=conversation_id)
        return {"items": [scheduled_message_view(item) for item in items]}

    @app.post(
        "/api/service-inbox/{conversation_id}/scheduled-messages",
        status_code=201,
        dependencies=web_access,
    )
    async def create_service_inbox_scheduled_message(
        conversation_id: str, body: ScheduledMessageInput,
    ):
        conversation = active_scheduled_message_conversation(conversation_id)
        try:
            message = scheduled_messages.create(
                conversation_id,
                body.text,
                body.scheduled_at,
                follower_id=conversation.get("follower_id"),
                recipient_name=conversation.get("follower_id", ""),
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        return scheduled_message_view(message)

    @app.get(
        "/api/service-inbox/{conversation_id}/scheduled-messages/{message_id}",
        dependencies=web_access,
    )
    async def get_service_inbox_scheduled_message(conversation_id: str, message_id: str):
        return scheduled_message_view(scheduled_message_in_conversation(conversation_id, message_id))

    @app.put(
        "/api/service-inbox/{conversation_id}/scheduled-messages/{message_id}",
        dependencies=web_access,
    )
    async def update_service_inbox_scheduled_message(
        conversation_id: str, message_id: str, body: ScheduledMessageInput,
    ):
        active_scheduled_message_conversation(conversation_id)
        scheduled_message_in_conversation(conversation_id, message_id)
        try:
            message = scheduled_messages.update(
                message_id, {"text": body.text, "send_at": body.scheduled_at},
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        return scheduled_message_view(message)

    @app.delete(
        "/api/service-inbox/{conversation_id}/scheduled-messages/{message_id}",
        dependencies=web_access,
    )
    async def cancel_service_inbox_scheduled_message(conversation_id: str, message_id: str):
        scheduled_message_in_conversation(conversation_id, message_id)
        try:
            return scheduled_message_view(scheduled_messages.cancel(message_id))
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc

    @app.get("/api/scheduled-messages", dependencies=web_access)
    async def list_scheduled_messages():
        return {"items": [scheduled_message_view(item) for item in scheduled_messages.list_messages()]}

    @app.get("/api/scheduled-messages/{message_id}", dependencies=web_access)
    async def get_scheduled_message(message_id: str):
        return scheduled_message_view(scheduled_messages.get(message_id))

    @app.get("/api/state", dependencies=web_access)
    async def state():
        return runtime.snapshot()

    @app.post("/api/chat", dependencies=web_access)
    async def chat(body: ChatInput):
        return await registry.get("web").receive(body.message())

    @app.get("/api/events", dependencies=web_access)
    async def events(
        after: int = Query(default=0, ge=0, le=2**63 - 1), limit: int = Query(default=100, ge=1, le=100),
        recent: bool = False,
    ):
        return {"events": runtime.journal.events(after, limit, recent=recent)}

    @app.get("/api/stream", dependencies=web_access)
    async def stream(
        request: Request, after: int = Query(default=0, ge=0, le=2**63 - 1),
        once: bool = False,
    ):
        last_event = request.headers.get("last-event-id", "")
        if last_event.isascii() and last_event.isdecimal() and len(last_event) <= 19:
            after = max(after, min(int(last_event), 2**63 - 1))

        async def generate():
            cursor = after
            deadline = time.monotonic() + 30
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                batch = web.events(cursor)
                for event in batch:
                    cursor = event["id"]
                    yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if once or time.monotonic() >= deadline:
                    return
                if time.monotonic() - heartbeat >= 10:
                    yield ": keepalive\n\n"
                    heartbeat = time.monotonic()
                if len(batch) < 100:
                    await asyncio.sleep(0.5)
        return StreamingResponse(generate(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/memory", status_code=201, dependencies=web_access)
    async def remember(body: FactInput):
        return runtime.remember(body.subject, body.predicate, body.object, confidence=body.confidence)

    @app.post("/api/memory/erase", status_code=202, dependencies=web_access)
    async def erase(body: ErasureInput):
        return {"run_id": runtime.request_erasure(body.topic)}

    @app.post("/api/reminders", status_code=201, dependencies=web_access)
    async def schedule(body: ReminderInput):
        return runtime.schedule(body.content, body.due_at, body.recurrence_seconds)

    @app.delete("/api/reminders/{job_id}", dependencies=web_access)
    async def cancel_reminder(job_id: str):
        return runtime.schedules.cancel(BINDING, job_id)

    @app.post("/api/documents", status_code=201, dependencies=web_access)
    async def ingest(body: DocumentInput):
        return runtime.knowledge.upsert(body.name, body.text)

    @app.get("/api/search", dependencies=web_access)
    async def search(q: str = Query(min_length=1, max_length=512), limit: int = Query(default=8, ge=1, le=25)):
        return {"hits": runtime.knowledge.search(q, limit)}

    @app.post("/api/workflows", status_code=202, dependencies=web_access)
    async def research(body: ResearchInput):
        return {"run_id": runtime.research(body.query, body.follow_up)}

    @app.get("/api/workflows/{run_id}", dependencies=web_access)
    async def workflow(run_id: str):
        return runtime.dag.snapshot(run_id)

    @app.post("/api/workflows/{run_id}/approve", status_code=202, dependencies=web_access)
    async def approve(run_id: str, body: ApprovalInput):
        if not body.confirm:
            raise HTTPException(400, detail="Explicit confirmation is required.")
        runtime.approve_erasure(run_id)
        return {"run_id": run_id}

    @app.post("/api/workflows/{run_id}/cancel", dependencies=web_access)
    async def cancel(run_id: str):
        runtime.dag.cancel(run_id)
        return runtime.dag.snapshot(run_id)

    @app.get("/api/keyword-faq", dependencies=web_access)
    async def get_keyword_faq():
        return normalize_faq(faq_store(config.state_dir).read())

    @app.put("/api/keyword-faq", dependencies=web_access)
    async def put_keyword_faq(body: KeywordFaqInput):
        faq = normalize_faq(body.model_dump())
        faq_store(config.state_dir).write(faq)
        return faq

    @app.get("/api/keyword-replies", dependencies=web_access)
    async def list_keyword_replies():
        return {"rules": keyword_replies.list_rules()}

    @app.get("/api/faq-manager/faqs", dependencies=web_access)
    async def list_managed_faqs():
        return {"faqs": faq_manager.list_faqs()}

    @app.post("/api/faq-manager/faqs", status_code=201, dependencies=web_access)
    async def create_managed_faq(body: FAQManagerInput):
        return faq_manager.create_faq(body.model_dump())

    @app.patch("/api/faq-manager/faqs/{faq_id}", dependencies=web_access)
    async def update_managed_faq(faq_id: str, body: FAQManagerEditInput):
        return faq_manager.update_faq(faq_id, body.model_dump(exclude_unset=True))

    @app.post("/api/faq-manager/faqs/{faq_id}/enabled", dependencies=web_access)
    async def set_managed_faq_enabled(faq_id: str, body: KeywordReplyEnabledInput):
        return faq_manager.set_enabled(faq_id, body.enabled)

    @app.delete("/api/faq-manager/faqs/{faq_id}", status_code=204, dependencies=web_access)
    async def delete_managed_faq(faq_id: str):
        faq_manager.delete_faq(faq_id)
        return Response(status_code=204)

    @app.post("/api/faq-manager/preview", dependencies=web_access)
    async def preview_managed_faq(body: FAQManagerPreviewInput):
        if body.faq_id and body.draft is None:
            raise ValueError("试问编辑中的问题时必须提供当前草稿。")
        return faq_manager.preview(
            body.text,
            body.draft.model_dump() if body.draft else None,
            replacing_faq_id=body.faq_id,
        )

    @app.post("/api/keyword-replies", status_code=201, dependencies=web_access)
    async def create_keyword_reply(body: KeywordReplyInput):
        return keyword_replies.create_rule(body.model_dump())

    @app.patch("/api/keyword-replies/{rule_id}", dependencies=web_access)
    async def update_keyword_reply(rule_id: str, body: KeywordReplyEditInput):
        return keyword_replies.update_rule(rule_id, body.model_dump(exclude_unset=True))

    @app.post("/api/keyword-replies/{rule_id}/enabled", dependencies=web_access)
    async def set_keyword_reply_enabled(rule_id: str, body: KeywordReplyEnabledInput):
        return keyword_replies.set_enabled(rule_id, body.enabled)

    @app.delete("/api/keyword-replies/{rule_id}", status_code=204, dependencies=web_access)
    async def delete_keyword_reply(rule_id: str):
        keyword_replies.delete_rule(rule_id)
        return Response(status_code=204)

    @app.post("/api/keyword-replies/preview", dependencies=web_access)
    async def preview_keyword_reply(body: KeywordReplyPreviewInput):
        if body.rule_id and body.draft is None:
            raise ValueError("试问编辑中的规则时必须提供当前草稿。")
        return keyword_replies.preview(
            body.text,
            body.draft.model_dump() if body.draft else None,
            replacing_rule_id=body.rule_id,
        )

    @app.post("/api/keyword-faq/preview", dependencies=web_access)
    async def preview_keyword_faq(body: KeywordFaqPreviewInput):
        faq = normalize_faq(body.model_dump())
        reply, group = reply_for(faq, body.text)
        return {"reply": reply, "matched": reply is not None, "group": group}

    @app.get("/api/faq-handoff/faqs", dependencies=web_access)
    async def list_handoff_faqs(status: str | None = Query(default=None, max_length=20)):
        return {"faqs": faq_catalog.list_entries(status)}

    @app.post("/api/faq-handoff/faqs", status_code=201, dependencies=web_access)
    async def create_handoff_faq(body: FAQEntryInput):
        return faq_catalog.create_entry(body.model_dump())

    @app.patch("/api/faq-handoff/faqs/{entry_id}", dependencies=web_access)
    async def edit_handoff_faq(entry_id: str, body: FAQEntryEditInput):
        return faq_catalog.edit_entry(entry_id, body.model_dump(exclude_unset=True))

    @app.post("/api/faq-handoff/faqs/{entry_id}/publish", dependencies=web_access)
    async def publish_handoff_faq(entry_id: str):
        return faq_catalog.publish_entry(entry_id)

    @app.post("/api/faq-handoff/faqs/{entry_id}/archive", dependencies=web_access)
    async def archive_handoff_faq(entry_id: str):
        return faq_catalog.archive_entry(entry_id)

    @app.post("/api/faq-handoff/faqs/import", dependencies=web_access)
    async def import_handoff_faqs(body: FAQImportInput):
        imported = faq_catalog.import_entries(body.content)
        return {"imported": len(imported), "faqs": imported}

    @app.get("/api/faq-handoff/tickets", dependencies=web_access)
    async def list_handoff_tickets(status: str | None = Query(default=None, max_length=20)):
        tickets = handoffs.list_tickets(status=status)
        if status is None:
            tickets = [ticket for ticket in tickets if ticket["status"] in {"open", "assigned"}]
        return {"tickets": [_ticket_view(ticket) for ticket in tickets]}

    @app.patch("/api/faq-handoff/tickets/{ticket_id}", dependencies=web_access)
    async def update_handoff_ticket(ticket_id: str, body: HandoffTicketUpdateInput):
        update = body.model_dump(exclude_unset=True)
        ticket = handoffs.get_ticket(ticket_id)
        if ticket is None:
            raise KeyError(f"Unknown handoff ticket: {ticket_id}")
        if "assigned_to" in update:
            ticket = handoffs.assign(ticket_id, update["assigned_to"] or "")
        if "status" in update:
            ticket = handoffs.set_status(ticket_id, update["status"])
        return _ticket_view(ticket)

    @app.post("/api/faq-handoff/tickets/{ticket_id}/notes", dependencies=web_access)
    async def add_handoff_note(ticket_id: str, body: HandoffNoteInput):
        return _ticket_view(handoffs.add_internal_note(ticket_id, body.text, body.author))

    @app.post("/api/faq-handoff/tickets/{ticket_id}/response", dependencies=web_access)
    async def generate_handoff_response(ticket_id: str, body: HandoffResponseInput):
        generated = handoffs.generate_response(ticket_id, body.text)
        return {"response": generated["copy_text"], "ticket": _ticket_view(generated["ticket"])}

    @app.get("/api/lead-capture/forms", dependencies=web_access)
    async def get_lead_forms():
        return lead_capture.get_config()

    @app.get("/api/order-lookup", dependencies=web_access)
    async def get_order_lookup():
        data = JsonStore(Path(config.state_dir) / "order-lookup.json", {"orders": []}).read()
        orders = data.get("orders", [])
        return {"active": bool(orders), "count": len(orders)}

    @app.post("/api/order-lookup/preview", dependencies=web_access)
    async def preview_order_lookup(body: OrderLookupCsvInput):
        return preview_order_csv(body.csv_text, body.mapping or None)

    @app.post("/api/order-lookup/publish", dependencies=web_access)
    async def publish_order_lookup(body: OrderLookupCsvInput):
        result = publish_order_csv(body.csv_text, body.mapping or None, config.state_dir)
        return {"count": result["count"], "published": True}

    @app.put("/api/lead-capture/forms", dependencies=web_access)
    async def put_lead_forms(request: Request):
        try:
            config_body = await request.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(400, detail="Lead form body must be valid JSON.") from exc
        return lead_capture.save_config(config_body)

    @app.get("/api/leads", dependencies=web_access)
    async def get_leads(
        status: str | None = Query(default=None, max_length=32),
        tag: str | None = Query(default=None, max_length=80),
        assignee: str | None = Query(default=None, max_length=120),
        q: str | None = Query(default=None, max_length=500),
    ):
        return {"leads": lead_capture.list_leads(
            status=status, assigned_to=assignee, tag=tag, query=q,
        )}

    @app.patch("/api/leads/{lead_id}", dependencies=web_access)
    async def update_lead(lead_id: str, body: LeadUpdateInput):
        return lead_capture.update_lead(lead_id, body.model_dump(exclude_unset=True))

    @app.get("/api/leads/export.csv", dependencies=web_access)
    async def export_leads(
        status: str | None = Query(default=None, max_length=32),
        tag: str | None = Query(default=None, max_length=80),
        assignee: str | None = Query(default=None, max_length=120),
    ):
        leads = lead_capture.list_leads(status=status, assigned_to=assignee, tag=tag)
        configured_fields = {}
        for form in lead_capture.get_config()["forms"]:
            for field in form["fields"]:
                configured_fields.setdefault(field["key"], field["label"])
        for lead in leads:
            for key in (lead.get("data") or {}):
                configured_fields.setdefault(key, key)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "id", "status", "tag", "assigned_to", "form_name", "source_menu", "source_keyword",
            "consent_text", "created_at", "updated_at", "completed_at",
            *[f"{configured_fields[key]} ({key})" for key in configured_fields],
        ])
        for lead in leads:
            data = lead.get("data") or {}
            writer.writerow([
                lead.get("id", ""), lead.get("status", ""), lead.get("tag", ""),
                lead.get("assigned_to", ""), lead.get("form_name", ""), lead.get("source_menu", ""),
                lead.get("source_keyword", ""), lead.get("consent_text", ""),
                lead.get("created_at", ""), lead.get("updated_at", ""), lead.get("completed_at", ""),
                *[data.get(key, "") for key in configured_fields],
            ])
        content = "\ufeff" + output.getvalue()
        return Response(
            content, media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=leads.csv"},
        )

    def callback_signature_is_valid(signature: str, timestamp: str, nonce: str) -> bool:
        token = config.wechat_callback_token
        if not token:
            return True
        expected = hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode("utf-8")).hexdigest()
        return bool(signature) and compare_digest(signature, expected)

    @app.get("/wechat/callback")
    async def verify_wechat_callback(request: Request):
        params = request.query_params
        timestamp = params.get("timestamp", "")
        nonce = params.get("nonce", "")
        if not callback_signature_is_valid(params.get("signature", ""), timestamp, nonce):
            raise HTTPException(403, detail="Invalid WeChat callback signature.")
        return Response(params.get("echostr", ""), media_type="text/plain; charset=utf-8")

    @app.post("/wechat/callback")
    async def wechat_callback(request: Request):
        if request.query_params.get("encrypt_type", "").lower() == "aes":
            raise HTTPException(400, detail="Configure the WeChat account to use plaintext message mode.")
        params = request.query_params
        if not callback_signature_is_valid(
            params.get("signature", ""), params.get("timestamp", ""), params.get("nonce", "")
        ):
            raise HTTPException(403, detail="Invalid WeChat callback signature.")
        try:
            message_xml = ET.fromstring(await request.body())
        except ET.ParseError as exc:
            raise HTTPException(400, detail="Invalid WeChat XML message.") from exc
        if message_xml.tag != "xml":
            raise HTTPException(400, detail="Invalid WeChat XML message.")
        message_type = (message_xml.findtext("MsgType") or "").strip().lower()
        if message_type == "event":
            event = (message_xml.findtext("Event") or "").strip().upper()
            if event == "CLICK":
                sender = (message_xml.findtext("FromUserName") or "").strip()
                recipient = (message_xml.findtext("ToUserName") or "").strip()
                reply = resolve_click(rich_menus, message_xml.findtext("EventKey") or "")
                if sender and recipient and reply:
                    return Response(
                        _wechat_reply_xml(sender, recipient, reply),
                        media_type="application/xml; charset=utf-8",
                    )
            # VIEW actions open their URL in WeChat and usually do not generate a
            # callback. ACK them here if WeChat delivers a VIEW event anyway.
            return Response("success", media_type="text/plain; charset=utf-8")
        if message_type != "text":
            return Response("success", media_type="text/plain; charset=utf-8")

        sender = (message_xml.findtext("FromUserName") or "").strip()
        recipient = (message_xml.findtext("ToUserName") or "").strip()
        text = (message_xml.findtext("Content") or "").strip()
        message_id = (message_xml.findtext("MsgId") or "").strip()
        if not sender or not text:
            raise HTTPException(400, detail="WeChat text messages require a sender and content.")

        try:
            occurred_at = float(message_xml.findtext("CreateTime") or "")
        except ValueError:
            occurred_at = None

        if _requests_human(text):
            conversation = service_inbox.request_handoff(
                sender, text, message_id=message_id, occurred_at=occurred_at, platform=recipient,
            )
            if conversation["status"] == "closed":
                reply = "这条咨询已结束。如需再次咨询，请重新发送「转人工」。"
            elif conversation["status"] == "active":
                reply = "您的咨询正在由工作人员接待，补充消息已转达。"
            else:
                position = _service_queue_position(service_inbox, conversation["id"])
                reply = (
                    f"已为您转交人工客服，当前排队序号为第 {position} 位。客服会尽快回复您。"
                    "等待期间可继续发送消息，工作人员会一并查看。"
                )
            return Response(
                _wechat_reply_xml(sender, recipient, reply),
                media_type="application/xml; charset=utf-8",
            )

        open_conversation = service_inbox.get_open_conversation(sender, recipient)
        if open_conversation is not None:
            conversation = service_inbox.append_customer_message(
                sender, text, message_id=message_id, occurred_at=occurred_at, platform=recipient,
            ) or open_conversation
            if conversation["status"] == "pending":
                position = _service_queue_position(service_inbox, conversation["id"])
                reply = f"已收到您的补充消息，当前排队序号为第 {position} 位，请稍候。"
                return Response(
                    _wechat_reply_xml(sender, recipient, reply),
                    media_type="application/xml; charset=utf-8",
                )
            return Response("success", media_type="text/plain; charset=utf-8")

        # 已进入人工接待的消息先交给客服会话，避免其他互动流程抢走回复。
        poll_reply = reader_poll_conversation.respond(sender, text, str(request.base_url))
        if poll_reply is not None:
            response_xml = ET.Element("xml")
            ET.SubElement(response_xml, "ToUserName").text = sender
            ET.SubElement(response_xml, "FromUserName").text = recipient
            ET.SubElement(response_xml, "CreateTime").text = str(int(time.time()))
            ET.SubElement(response_xml, "MsgType").text = "text"
            ET.SubElement(response_xml, "Content").text = poll_reply
            return Response(
                ET.tostring(response_xml, encoding="utf-8"),
                media_type="application/xml; charset=utf-8",
            )

        survey_active = survey_conversation.has_active_conversation(sender)
        survey_resume = (
            survey_conversation.has_paused_conversation(sender)
            and text in {"继续", "继续答题"}
        )
        survey_start = conversation_surveys.match_keyword(text) is not None
        faq_match = None
        progress_reply = service_order_reply_for(text, sender, service_orders)
        lookup_reply = order_lookup_reply_for(text, config.state_dir)
        feedback_reply = feedback_conversation.respond(
            sender, text, occurred_at=occurred_at, message_id=message_id,
        )
        lead_sessions = lead_capture.store.read().get("sessions", {})
        resource_pickup = None
        if (
            progress_reply is None
            and feedback_reply is None
            and lookup_reply is None
            and not _requests_human(text)
            and not appointment_conversation.has_active_conversation(sender)
            and not feedback_conversation.has_active_conversation(sender)
            and sender not in lead_sessions
            and not appointment_conversation.is_customer_command(text)
            and not feedback_conversation.is_customer_command(text)
            and not service_menu.handles_message(sender, text)
            and not survey_start
            and not survey_active
            and not survey_resume
        ):
            resource_pickup = resources.handle_message(
                text, request_id=f"{sender}:{message_id}" if message_id else "",
            )
        if (
            progress_reply is None
            and lookup_reply is None
            and feedback_reply is None
            and resource_pickup is None
            and not appointment_conversation.has_active_conversation(sender)
            and not feedback_conversation.has_active_conversation(sender)
            and sender not in lead_sessions
            and not appointment_conversation.is_customer_command(text)
            and not feedback_conversation.is_customer_command(text)
            and not service_menu.handles_message(sender, text)
            and lead_capture.find_trigger(text)[0] is None
            and not survey_start
            and not survey_active
            and not survey_resume
        ):
            matched_coupon = coupons.match_keyword(text)
            if matched_coupon and access_token and not coupon_public_base_url:
                return Response(
                    _wechat_reply_xml(sender, recipient, "优惠券暂时无法领取，请联系店主完成服务配置。"),
                    media_type="application/xml; charset=utf-8",
                )
            else:
                claimed_coupon = coupons.claim(sender, text)
                if claimed_coupon is not None:
                    ticket = claimed_coupon.get("ticket") or claimed_coupon.get("access_token") or ""
                    coupon_url = coupon_entry_url(request, claimed_coupon["id"], ticket)
                    reply = (
                        f"已为您领取《{claimed_coupon.get('name', '优惠券')}》。"
                        f"\n有效期至：{claimed_coupon.get('valid_until', '')}"
                        f"\n个人券码：{coupon_url}"
                    )
                    return Response(_wechat_reply_xml(sender, recipient, reply), media_type="application/xml; charset=utf-8")
                reply = None
        else:
            reply = None
        if progress_reply is not None:
            reply = progress_reply
        elif feedback_reply is not None:
            reply = feedback_reply
        else:
            # Keep explicit order commands available during another guided chat.
            progress_reply = service_order_reply_for(text, sender, service_orders)
            if progress_reply is not None:
                reply = progress_reply
            elif lookup_reply is not None:
                reply = lookup_reply
            elif (
                appointment_conversation.has_active_conversation(sender)
                or appointment_conversation.is_customer_command(text)
            ):
                reply = appointment_conversation.respond(sender, text)
            elif survey_start or survey_resume:
                service_menu.clear_navigation(sender)
                reply = survey_conversation.respond(sender, text, message_id=message_id)
            elif service_menu.handles_message(sender, text):
                reply, form_id, source_menu = service_menu.respond_with_action(sender, text)
                if form_id:
                    try:
                        lead_result = lead_capture.start(
                            sender, form_id, source_menu=source_menu or "服务菜单",
                            source_keyword=text, occurred_at=occurred_at, message_id=message_id,
                        )
                        reply = lead_result["reply"]
                    except KeyError:
                        reply = "此服务暂时无法提交需求，请稍后再试。"
            elif survey_active:
                reply = survey_conversation.respond(sender, text, message_id=message_id)
                if reply is None:
                    faq = normalize_faq(faq_store(config.state_dir).read())
                    configured_reply, _ = reply_for(faq, text)
                    faq_match = faq_catalog.match(text)
                    if faq_match["confidence"] == "high":
                        reply = _render_faq_answer(faq_match["faq"])
                    elif configured_reply:
                        reply = configured_reply
            elif resource_pickup is not None:
                reply = resource_pickup["reply"]
                if resource_pickup.get("kind") == "file":
                    reply = f"《{resource_pickup['name']}》"
                    if resource_pickup.get("description"):
                        reply += f"\n说明：{resource_pickup['description']}"
                    reply += f"\n下载资料：{request.base_url}resource-pickup/files/{resource_pickup['resource_id']}"
            else:
                lead_result = lead_capture.respond(
                    sender, text, occurred_at=occurred_at, message_id=message_id,
                )
                if lead_result is not None:
                    reply = lead_result["reply"]
                else:
                    faq = normalize_faq(faq_store(config.state_dir).read())
                    faq_reply, group_name = reply_for(faq, text)
                    group = next((item for item in faq["groups"] if item["name"] == group_name), None)
                    faq_form_id = group.get("lead_form_id") if group else None
                    form_id, keyword = lead_capture.find_trigger(text)
                    if faq_form_id or form_id:
                        try:
                            lead_result = lead_capture.start(
                                sender, faq_form_id or form_id,
                                source_menu=(f"关键词 FAQ：{group_name}" if faq_form_id else ""),
                                source_keyword=text if faq_form_id else keyword or text,
                                occurred_at=occurred_at, message_id=message_id,
                            )
                            reply = lead_result["reply"]
                        except KeyError:
                            reply = "此服务暂时无法提交需求，请稍后再试。"
                    else:
                        reply = appointment_conversation.respond(sender, text)
                        if reply is None:
                            reply, form_id, source_menu = service_menu.respond_with_action(sender, text)
                        if form_id:
                            try:
                                lead_result = lead_capture.start(
                                    sender, form_id, source_menu=source_menu or "服务菜单",
                                    source_keyword=keyword or text,
                                    occurred_at=occurred_at, message_id=message_id,
                                )
                                reply = lead_result["reply"]
                            except KeyError:
                                reply = "此服务暂时无法提交需求，请稍后再试。"
                        if reply is None:
                            if survey_conversation.has_active_conversation(sender):
                                faq_match = faq_catalog.match(text)
                                if faq_match["confidence"] == "high":
                                    reply = _render_faq_answer(faq_match["faq"])
                                elif faq_reply is not None:
                                    reply = faq_reply
                                else:
                                    reply = survey_conversation.respond(sender, text, message_id=message_id)
                            else:
                                reply = survey_conversation.respond(sender, text, message_id=message_id)
                                if reply is None:
                                    keyword_faq = faq_manager.match(text)
                                    if keyword_faq is not None:
                                        reply = keyword_faq["answer"]
                                    else:
                                        faq_match = faq_catalog.match(text)
                                        if faq_match["confidence"] == "high":
                                            reply = _render_faq_answer(faq_match["faq"])
                                        else:
                                            reply = faq_reply

            if reply is None:
                if faq_match is None:
                    faq_match = faq_catalog.match(text)
                if faq_match["confidence"] == "high":
                    reply = _render_faq_answer(faq_match["faq"])
                else:
                    confidence = faq_match["confidence"]
                    reason = "low_confidence" if confidence == "low" else "uncovered"
                    ticket = handoffs.create_ticket(
                        sender, text, reason, message_id=message_id,
                        confidence=confidence, occurred_at=occurred_at,
                    )
                    reply = (
                        f"暂未找到可靠答案，已为您转交人工客服。工单编号：{ticket['id']}\n"
                        "您可以继续补充问题，工作人员会尽快跟进。"
                    )

        return Response(
            _wechat_reply_xml(sender, recipient, reply),
            media_type="application/xml; charset=utf-8",
        )

    @app.post("/webhook/messages", dependencies=webhook_access)
    async def webhook_chat(body: WebhookInput):
        return await registry.get("webhook").receive(body.message())

    @app.get("/webhook/events", dependencies=webhook_access)
    async def webhook_events(after: int = Query(default=0, ge=0, le=2**63 - 1)):
        return {"events": webhook.events(after)}

    return app
