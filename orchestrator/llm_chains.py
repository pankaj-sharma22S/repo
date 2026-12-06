"""Reusable LangChain chains for evidence-grounded text generation."""
from __future__ import annotations

from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable

from .settings import make_model


def build_chat_chain(
    system_prompt: str,
    human_prompt: str,
) -> Runnable[dict[str, Any], Any]:
    """Compose a chat prompt and the configured model as a LangChain chain."""
    prompt = ChatPromptTemplate.from_messages(
        [("system", system_prompt), ("human", human_prompt)]
    )
    return prompt | make_model()
