"""小型活动发布、微信报名和到场签到。"""

from .callback import EventSignupConversation
from .store import EventSignupStore, KeywordConflictError

__all__ = ["EventSignupConversation", "EventSignupStore", "KeywordConflictError"]
