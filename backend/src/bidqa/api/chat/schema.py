"""POST /api/chat/stream 请求模型（docs/01 §3.3）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from bidqa.config import CHAT_FILE_MAX_TOTAL


class ChatStreamRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)
    web_enabled: bool = False
    image_refs: list[str] = Field(default_factory=list, max_length=CHAT_FILE_MAX_TOTAL)
    file_refs: list[str] = Field(default_factory=list, max_length=CHAT_FILE_MAX_TOTAL)  # 与图片合计 ≤3
    provider: str | None = Field(default=None, max_length=64)
    client_msg_id: str | None = Field(default=None, max_length=64)
    lang: Literal["zh", "en"] = "zh"  # 界面语言 → 回答语言（P1；旧 payload 缺省 zh 不受影响）
    # A7 重新生成：就地重跑最后一条回答（替换落库的 assistant item，不新增问答对）。
    # 必须带 conversation_id；message 必须是该轮原问题（前端从本地消息取回）。
    regenerate: bool = False

    @model_validator(mode="after")
    def _combined_attachments_limit(self) -> "ChatStreamRequest":
        if len(self.image_refs) + len(self.file_refs) > CHAT_FILE_MAX_TOTAL:
            raise ValueError(f"图片 + 文件附件合计最多 {CHAT_FILE_MAX_TOTAL} 个")
        return self
