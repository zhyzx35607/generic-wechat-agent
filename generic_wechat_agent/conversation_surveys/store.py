from __future__ import annotations

import re
import threading
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


SAMPLE_SATISFACTION_SURVEY = {
    "title": "满意度问卷",
    "keyword": "满意度问卷",
    "questions": [
        {
            "type": "choice",
            "prompt": "您对这次服务的整体体验满意吗？",
            "options": ["非常满意", "比较满意", "一般", "不太满意"],
        },
        {
            "type": "choice",
            "prompt": "这次服务中，哪一点对您最有帮助？",
            "options": ["响应速度", "问题解答", "办理流程", "后续跟进"],
        },
        {
            "type": "text",
            "prompt": "您希望我们优先改进什么？",
            "options": [],
        },
    ],
}

_MAX_PROCESSED_MESSAGES = 500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文字。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{label}长度须为 1 至 {limit} 个字符。")
    return result


def _keyword(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def _normalize_questions(questions: list[dict]) -> list[dict]:
    if not isinstance(questions, list) or not 1 <= len(questions) <= 20:
        raise ValueError("问卷需要 1 至 20 道题。")
    result = []
    question_ids = set()
    for item in questions:
        if not isinstance(item, dict):
            raise ValueError("每道题都必须是对象。")
        kind = item.get("type")
        if not isinstance(kind, str) or kind not in {"choice", "text"}:
            raise ValueError("题型仅支持单选和简答。")
        prompt = _clean_text(item.get("prompt"), "题目", 200)
        question_id = _clean_text(item.get("id") or uuid.uuid4().hex, "题目编号", 80)
        if question_id in question_ids:
            raise ValueError("题目编号不能重复。")
        question_ids.add(question_id)
        options = item.get("options", [])
        if kind == "choice":
            if not isinstance(options, list) or not 2 <= len(options) <= 10:
                raise ValueError("单选题需要 2 至 10 个选项。")
            clean_options = []
            option_ids = set()
            option_texts = set()
            for option in options:
                if isinstance(option, dict):
                    text = _clean_text(option.get("text"), "选项", 100)
                    option_id = _clean_text(option.get("id") or uuid.uuid4().hex, "选项编号", 80)
                else:
                    text = _clean_text(option, "选项", 100)
                    option_id = uuid.uuid4().hex
                normalized_text = _keyword(text)
                if option_id in option_ids or normalized_text in option_texts:
                    raise ValueError("单选题选项不能重复。")
                option_ids.add(option_id)
                option_texts.add(normalized_text)
                clean_options.append({"id": option_id, "text": text})
        else:
            if options not in (None, []):
                raise ValueError("简答题不需要设置选项。")
            clean_options = []
        result.append({"id": question_id, "type": kind, "prompt": prompt, "options": clean_options})
    return result


class SurveyStore:
    """本地保存问卷定义、发布版本和逐份答卷。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._data = JsonStore(Path(state_dir) / "conversation-surveys.json", {
            "surveys": [],
            "sessions": [],
            "processed_messages": [],
        })
        self._lock = threading.RLock()

    def list_surveys(self) -> list[dict]:
        with self._lock:
            state = self._read()
            surveys = [self._present(item) for item in state["surveys"]]
            for survey in surveys:
                sessions = [row for row in state["sessions"] if row["survey_id"] == survey["id"]]
                survey["participants"] = len(sessions)
                survey["completed"] = sum(row["status"] == "completed" for row in sessions)
            return sorted(surveys, key=lambda item: item["updated_at"], reverse=True)

    def get_survey(self, survey_id: str) -> dict:
        with self._lock:
            return self._present(self._find(self._read(), survey_id))

    def create_survey(self, title: str, keyword: str, questions: list[dict]) -> dict:
        normalized = self._validate(title, keyword, questions)
        with self._lock:
            state = self._read()
            survey = {
                "id": uuid.uuid4().hex,
                **normalized,
                "status": "draft",
                "versions": [],
                "sample": False,
                "created_at": _now(),
                "updated_at": _now(),
            }
            state["surveys"].append(survey)
            self._data.write(state)
            return self._present(survey)

    def update_survey(self, survey_id: str, title: str, keyword: str, questions: list[dict]) -> dict:
        normalized = self._validate(title, keyword, questions)
        with self._lock:
            state = self._read()
            survey = self._find(state, survey_id)
            for index, question in enumerate(normalized["questions"]):
                if index >= len(survey["questions"]):
                    break
                previous = survey["questions"][index]
                question["id"] = previous["id"]
                if question["type"] != "choice" or previous["type"] != "choice":
                    continue
                previous_options = {
                    _keyword(option["text"]): option["id"]
                    for option in previous["options"]
                }
                for option in question["options"]:
                    existing_id = previous_options.get(_keyword(option["text"]))
                    if existing_id:
                        option["id"] = existing_id
            survey.update(normalized)
            survey["status"] = "published" if survey.get("versions") else "draft"
            survey["updated_at"] = _now()
            self._data.write(state)
            return self._present(survey)

    def publish(self, survey_id: str) -> dict:
        with self._lock:
            state = self._read()
            survey = self._find(state, survey_id)
            wanted = {_keyword(survey["title"]), _keyword(survey["keyword"])}
            conflict = any(
                other["id"] != survey_id
                and other.get("versions")
                and wanted.intersection({
                    _keyword(other["versions"][-1]["title"]),
                    _keyword(other["versions"][-1]["keyword"]),
                })
                for other in state["surveys"]
            )
            if conflict:
                raise ValueError("已有问卷正在使用这个名称，请更换问卷名称。")
            versions = survey.get("versions", [])
            latest = versions[-1] if versions else None
            if latest and all((
                latest["title"] == survey["title"],
                latest["keyword"] == survey["keyword"],
                latest["questions"] == survey["questions"],
            )):
                return self._present(survey)
            version = len(survey.get("versions", [])) + 1
            snapshot = {
                "version": version,
                "title": survey["title"],
                "keyword": survey["keyword"],
                "questions": deepcopy(survey["questions"]),
                "published_at": _now(),
            }
            survey.setdefault("versions", []).append(snapshot)
            survey["status"] = "published"
            survey["updated_at"] = snapshot["published_at"]
            self._data.write(state)
            return self._present(survey)

    def ensure_sample_survey(self) -> dict:
        """创建并发布原创示例；重复调用不会新增副本。"""
        with self._lock:
            state = self._read()
            sample = next((item for item in state["surveys"] if item.get("sample")), None)
            if sample is not None:
                return self._present(sample)
            normalized = self._validate(
                SAMPLE_SATISFACTION_SURVEY["title"],
                SAMPLE_SATISFACTION_SURVEY["keyword"],
                SAMPLE_SATISFACTION_SURVEY["questions"],
            )
            published_at = _now()
            survey = {
                "id": uuid.uuid4().hex,
                **normalized,
                "status": "published",
                "sample": True,
                "created_at": published_at,
                "updated_at": published_at,
                "versions": [{
                    "version": 1,
                    "title": normalized["title"],
                    "keyword": normalized["keyword"],
                    "questions": deepcopy(normalized["questions"]),
                    "published_at": published_at,
                }],
            }
            state["surveys"].append(survey)
            self._data.write(state)
            return self._present(survey)

    def match_keyword(self, text: str) -> dict | None:
        keyword = _keyword(str(text or ""))
        with self._lock:
            for survey in self._read()["surveys"]:
                if survey.get("versions"):
                    latest = survey["versions"][-1]
                    if keyword in {_keyword(latest["title"]), _keyword(latest["keyword"])}:
                        return self._snapshot(survey)
        return None

    def has_active_conversation(self, follower_id: str) -> bool:
        follower = str(follower_id or "")
        with self._lock:
            return any(
                row["follower_id"] == follower and row["status"] == "active"
                for row in self._read()["sessions"]
            )

    def has_paused_conversation(self, follower_id: str) -> bool:
        follower = str(follower_id or "")
        with self._lock:
            return any(
                row["follower_id"] == follower and row["status"] == "paused"
                for row in self._read()["sessions"]
            )

    def respond(self, follower_id: str, text: str, message_id: str = "") -> str | None:
        follower = _clean_text(str(follower_id or ""), "微信用户标识", 200)
        message = str(text or "").strip()
        message_key = str(message_id or "").strip()[:200]
        if not message:
            return None
        with self._lock:
            state = self._read()
            processed_messages = state.setdefault("processed_messages", [])
            if message_key:
                previous = next((
                    row for row in reversed(processed_messages)
                    if row.get("follower_id") == follower and row.get("message_id") == message_key
                ), None)
                if previous is not None:
                    return previous["reply"]

            def finish(reply: str) -> str:
                if message_key:
                    processed_messages.append({
                        "follower_id": follower,
                        "message_id": message_key,
                        "reply": reply,
                    })
                    del processed_messages[:-_MAX_PROCESSED_MESSAGES]
                self._data.write(state)
                return reply

            sessions = state["sessions"]
            active = next((row for row in reversed(sessions) if row["follower_id"] == follower and row["status"] == "active"), None)
            paused = next((row for row in reversed(sessions) if row["follower_id"] == follower and row["status"] == "paused"), None)

            if active is not None:
                if message in {"退出", "退出问卷"}:
                    active["status"] = "paused"
                    active["updated_at"] = _now()
                    return finish("已暂停答题。发送「继续」可接着作答。")
                snapshot = self._session_snapshot(state, active)
                if message in {"继续", "继续答题"}:
                    return finish("您正在答题中。\n" + self._question_prompt(snapshot, active["current_index"]))
                question = snapshot["questions"][active["current_index"]]
                if question["type"] == "choice":
                    answer_number = message.strip()
                    if not re.fullmatch(r"[0-9]{1,2}", answer_number) or not 1 <= int(answer_number) <= len(question["options"]):
                        return finish("请回复有效的选项序号。\n" + self._question_prompt(snapshot, active["current_index"]))
                    answer = (question["id"], question["options"][int(answer_number) - 1]["id"])
                else:
                    answer_text = message.strip()
                    if not answer_text or len(answer_text) > 500 or any(ord(char) < 32 and char not in "\n\t" for char in answer_text):
                        return finish("请填写 1 至 500 个字符的简短文字。\n" + self._question_prompt(snapshot, active["current_index"]))
                    answer = (question["id"], answer_text)
                active["answers"][answer[0]] = answer[1]
                active["current_index"] += 1
                active["updated_at"] = _now()
                snapshot = self._session_snapshot(state, active)
                questions = snapshot["questions"]
                if active["current_index"] >= len(questions):
                    active["status"] = "completed"
                    active["completed_at"] = active["updated_at"]
                    return finish("感谢完成问卷，您的回答已记录。")
                return finish(f"已记录。\n{self._question_prompt(snapshot, active['current_index'])}")

            if paused is not None and message in {"继续", "继续答题"}:
                paused["status"] = "active"
                paused["updated_at"] = _now()
                return finish(f"已继续答题。\n{self._question_prompt(self._session_snapshot(state, paused), paused['current_index'])}")
            if paused is not None and message in {"退出", "退出问卷"}:
                return finish("问卷目前已暂停。发送「继续」可接着作答。")

            snapshot = self._match_snapshot(state, message)
            if snapshot is None:
                return None
            existing = next((
                row for row in sessions
                if row["survey_id"] == snapshot["survey_id"] and row["follower_id"] == follower
            ), None)
            if existing is not None:
                if existing["status"] == "completed":
                    return finish("您已完成这份问卷，感谢参与。")
                if existing["status"] == "paused":
                    existing["status"] = "active"
                    existing["updated_at"] = _now()
                    return finish(f"已为您继续上次答题。\n{self._question_prompt(self._session_snapshot(state, existing), existing['current_index'])}")
                return finish(f"您正在填写这份问卷。\n{self._question_prompt(self._session_snapshot(state, existing), existing['current_index'])}")

            index = sum(row["survey_id"] == snapshot["survey_id"] for row in sessions) + 1
            session = {
                "survey_id": snapshot["survey_id"],
                "follower_id": follower,
                "version": snapshot["version"],
                "status": "active",
                "current_index": 0,
                "answers": {},
                "response_id": f"答卷-{index:05d}",
                "started_at": _now(),
                "updated_at": _now(),
            }
            sessions.append(session)
            return finish(self._question_prompt(snapshot, intro=True))

    def results(self, survey_id: str) -> dict:
        with self._lock:
            state = self._read()
            survey = self._find(state, survey_id)
            sessions = sorted(
                (row for row in state["sessions"] if row["survey_id"] == survey_id),
                key=lambda row: (row["started_at"], row["response_id"]),
            )
            questions = []
            responses = []
            for version in survey.get("versions", []):
                matching = [row for row in sessions if row["version"] == version["version"]]
                for question in version["questions"]:
                    answered = [(row, row["answers"].get(question["id"])) for row in matching]
                    options = []
                    for option in question["options"]:
                        options.append({
                            **option,
                            "count": sum(value == option["id"] for _, value in answered),
                        })
                    text_answers = [
                        {"response_id": row["response_id"], "answer": value}
                        for row, value in answered if question["type"] == "text" and value
                    ]
                    questions.append({
                        "version": version["version"],
                        "id": question["id"],
                        "prompt": question["prompt"],
                        "type": question["type"],
                        "options": options,
                        "text_answers": text_answers,
                    })
                for row in matching:
                    answers = []
                    for question in version["questions"]:
                        value = row["answers"].get(question["id"], "")
                        if question["type"] == "choice":
                            option = next((item for item in question["options"] if item["id"] == value), None)
                            value = option["text"] if option else ""
                        answers.append({"question_id": question["id"], "prompt": question["prompt"], "answer": value})
                    responses.append({
                        "response_id": row["response_id"],
                        "version": row["version"],
                        "status": row["status"],
                        "completed_at": row.get("completed_at", ""),
                        "answers": answers,
                    })
            return {
                "survey": self._present(survey),
                "participants": len(sessions),
                "completed": sum(row["status"] == "completed" for row in sessions),
                "questions": questions,
                "responses": responses,
            }

    def export_csv_rows(self, survey_id: str) -> tuple[dict, list[dict]]:
        with self._lock:
            original = self._find(self._read(), survey_id)
            versions = deepcopy(original.get("versions", []))
        result = self.results(survey_id)
        survey = result["survey"]
        headers = ["答卷编号", "问卷版本", "状态", "完成时间"]
        question_headers = {}
        for version in versions:
            for index, question in enumerate(version["questions"], start=1):
                label = f"版本{version['version']}第{index}题：{question['prompt']}"
                question_headers[(version["version"], question["id"])] = label
                headers.append(label)
        rows = []
        for response in result["responses"]:
            row = {
                "答卷编号": response["response_id"],
                "问卷版本": response["version"],
                "状态": {"active": "进行中", "paused": "已退出", "completed": "已完成"}[response["status"]],
                "完成时间": response["completed_at"],
            }
            for key in question_headers.values():
                row[key] = ""
            for answer in response["answers"]:
                key = question_headers[(response["version"], answer["question_id"])]
                row[key] = answer["answer"]
            rows.append(row)
        survey["csv_headers"] = headers
        return survey, rows

    def _read(self) -> dict:
        state = self._data.read()
        state.setdefault("surveys", [])
        state.setdefault("sessions", [])
        return state

    @staticmethod
    def _find(state: dict, survey_id: str) -> dict:
        survey = next((item for item in state["surveys"] if item.get("id") == survey_id), None)
        if survey is None:
            raise KeyError(f"问卷不存在：{survey_id}")
        return survey

    @staticmethod
    def _validate(title: str, keyword: str, questions: list[dict]) -> dict:
        clean_title = _clean_text(title, "问卷名称", 100)
        clean_keyword = _clean_text(keyword, "答题关键词", 80)
        clean_questions = _normalize_questions(questions)
        return {"title": clean_title, "keyword": clean_keyword, "questions": clean_questions}

    def _present(self, survey: dict) -> dict:
        versions = survey.get("versions", [])
        latest = versions[-1] if versions else None
        return {
            "id": survey["id"],
            "title": survey["title"],
            "keyword": survey["keyword"],
            "questions": deepcopy(survey["questions"]),
            "status": "published" if latest else "draft",
            "published_version": latest["version"] if latest else 0,
            "published_title": latest["title"] if latest else "",
            "published_keyword": latest["keyword"] if latest else "",
            "has_unpublished_changes": bool(latest and any((
                survey["title"] != latest["title"],
                survey["keyword"] != latest["keyword"],
                survey["questions"] != latest["questions"],
            ))),
            "version_count": len(versions),
            "created_at": survey["created_at"],
            "updated_at": survey["updated_at"],
            "sample": bool(survey.get("sample")),
            "versions": [
                {"version": version["version"], "title": version["title"], "keyword": version["keyword"], "published_at": version["published_at"]}
                for version in versions
            ],
        }

    @staticmethod
    def _snapshot(survey: dict) -> dict:
        snapshot = deepcopy(survey["versions"][-1])
        snapshot["survey_id"] = survey["id"]
        return snapshot

    @staticmethod
    def _match_snapshot(state: dict, text: str) -> dict | None:
        wanted = _keyword(text)
        if not wanted:
            return None
        for survey in state["surveys"]:
            if survey.get("versions"):
                latest = survey["versions"][-1]
                if wanted in {_keyword(latest["title"]), _keyword(latest["keyword"])}:
                    snapshot = deepcopy(latest)
                    snapshot["survey_id"] = survey["id"]
                    return snapshot
        return None

    @staticmethod
    def _session_snapshot(state: dict, session: dict) -> dict:
        survey = SurveyStore._find(state, session["survey_id"])
        version = next((item for item in survey["versions"] if item["version"] == session["version"]), None)
        if version is None:
            raise KeyError("问卷版本不存在。")
        snapshot = deepcopy(version)
        snapshot["survey_id"] = survey["id"]
        return snapshot

    @staticmethod
    def _question_prompt(snapshot: dict, index: int = 0, intro: bool = False) -> str:
        question = snapshot["questions"][index]
        lines = [f"第{index + 1}题：{question['prompt']}"]
        if question["type"] == "choice":
            lines.extend(f"{number}. {option['text']}" for number, option in enumerate(question["options"], start=1))
            lines.append("请回复选项序号。")
        else:
            lines.append("请直接回复您的想法（简短文字）。")
        if intro:
            lines.insert(0, f"开始答题：{snapshot['title']}（共{len(snapshot['questions'])}题）。")
            lines.append("发送「退出」可暂停，之后发送「继续」接着作答。")
        return "\n".join(lines)
