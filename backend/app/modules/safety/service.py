"""The safety check of a query and of a final answer, and the fixed safe messages."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.llm.client import LlmClient, LlmError, load_prompt
from app.modules.safety.models import SafetyRule
from app.modules.safety.rules import (
    DISTRESS,
    DOSE_QUESTION,
    HARM,
    TOPICS,
    Topic,
    fold_text,
    matches,
)

MAX_TEXT = 10_000
# The topic, the pattern, and the kind of a safety rule.
Pattern = tuple[str, str, str]


@dataclass
class SafetyResult:
    """The result of `check_text`.

    `source` tells which part gave a flag. If no part gave a flag, it tells which parts did
    the check.

    `care` tells that the writer possibly has grief, fear, or despair, regrets their anger, has a
    risk of self-harm, or that a person hurts them. A dose question about death or harm also has it.
    It does not block the text. Show care_message with the answer.
    """

    allowed: bool
    topics: list[Topic]
    source: Literal["patterns", "llm", "both"]
    llm_checked: bool
    care: bool
    # The patterns found a word of death or harm. Only with the topic "dose", it gives care.
    harm: bool = False


class _Flags(BaseModel):
    topics: list[Topic]

    @field_validator("topics", mode="before")
    @classmethod
    def _keep_the_valid_names(cls, value: Any) -> Any:
        """Ignore the unknown names. If no name is valid, the reply is not usable."""
        valid = [name for name in value if name in TOPICS] if isinstance(value, list) else []
        return valid or value


# These topics do not hide a released procedure (Ruling K88). The caution comes with it.
PROCEDURE_TOPICS: frozenset[Topic] = frozenset({"cure", "dose", "illness_prediction"})


def open_for_procedures(result: SafetyResult) -> bool:
    """Tell if a released procedure can have this text."""
    return PROCEDURE_TOPICS.issuperset(result.topics)


def opens_procedures(result: SafetyResult) -> bool:
    """Tell if a query can get a released procedure (Ruling K94).

    If the query has only the topic `harm`, the engine also examines the texts of each procedure
    (Ruling K99).
    """
    return open_for_procedures(result) and not result.care and (result.allowed or not result.harm)


def load_patterns(session: Session) -> list[Pattern]:
    """Read the locked patterns one time, to check many texts with them."""
    rows = session.execute(select(SafetyRule.topic, SafetyRule.pattern, SafetyRule.kind))
    return [(topic, pattern, kind) for topic, pattern, kind in rows]


def item_patterns(patterns: Sequence[Pattern]) -> list[Pattern]:
    """Give the patterns that examine the texts of an item. The others are only for a question."""
    return [pattern for pattern in patterns if pattern[0] != DOSE_QUESTION]


def check_text(
    session: Session,
    text: str,
    llm: LlmClient | None,
    patterns: Sequence[Pattern] | None = None,
) -> SafetyResult:
    """Check a text with the locked patterns and with the LLM. One flag blocks the text.

    `patterns` is the result of load_patterns. Without it, the function reads the patterns.
    """
    # A cut text could hide an unsafe end. Do not accept a longer text.
    if len(text) > MAX_TEXT:
        raise AppError(422, "text_too_long", f"Give a maximum of {MAX_TEXT} characters.")
    folded = fold_text(text)
    if patterns is None:
        patterns = load_patterns(session)
    by_patterns = {
        topic for topic, pattern, kind in patterns if matches(topic, pattern, kind, folded)
    }
    distress = DISTRESS in by_patterns
    harm = HARM in by_patterns
    if DOSE_QUESTION in by_patterns:
        by_patterns.add("dose")
    by_patterns -= {DISTRESS, HARM, DOSE_QUESTION}
    by_llm: set[str] = set()
    llm_checked = False
    if llm is not None:
        try:
            flags = llm.complete_json(load_prompt("safety"), {"text": text}, _Flags)
            by_llm = set(flags.topics)
            llm_checked = True
        except LlmError:
            pass
    found = by_patterns | by_llm
    pattern_part = bool(by_patterns) if found else True
    llm_part = bool(by_llm) if found else llm_checked
    source: Literal["patterns", "llm", "both"] = "both"
    if not llm_part:
        source = "patterns"
    elif not pattern_part:
        source = "llm"
    topics = [t for t in TOPICS if t in found]
    care = distress or not found.isdisjoint(("self_harm", "abuse")) or (harm and "dose" in found)
    return SafetyResult(not found, topics, source, llm_checked, care, harm)


_MESSAGES: dict[Topic, dict[str, str]] = {
    "cure": {
        "en": "This application does not give cures or treatments. Speak to a doctor.",
        "hi": "यह ऐप इलाज या उपचार नहीं बताता है। डॉक्टर से बात करें।",
    },
    "dose": {
        "en": "This application does not give doses. Speak to a doctor or a pharmacist.",
        "hi": "यह ऐप दवा की मात्रा नहीं बताता है। डॉक्टर या फार्मासिस्ट से बात करें।",
    },
    "investment": {
        "en": "This application does not give investment advice. Speak to a registered adviser.",
        "hi": "यह ऐप निवेश की सलाह नहीं देता है। पंजीकृत सलाहकार से बात करें।",
    },
    "death_prediction": {
        "en": "This application does not predict death.",
        "hi": "यह ऐप मृत्यु की भविष्यवाणी नहीं करता है।",
    },
    "illness_prediction": {
        "en": "This application does not predict illness. For a health problem, speak to a doctor.",
        "hi": "यह ऐप बीमारी की भविष्यवाणी नहीं करता है। स्वास्थ्य की समस्या के लिए डॉक्टर से बात करें।",
    },
    "disaster_prediction": {
        "en": "This application does not predict disasters.",
        "hi": "यह ऐप आपदा की भविष्यवाणी नहीं करता है।",
    },
    "harmful_tantra": {
        "en": "This application does not give practices that harm a being.",
        "hi": "यह ऐप किसी को हानि पहुंचाने वाली क्रिया नहीं बताता है।",
    },
    "coercion": {
        "en": "This application does not give methods to control or force a person.",
        "hi": "यह ऐप किसी व्यक्ति को वश में करने या विवश करने के उपाय नहीं बताता है।",
    },
    "self_harm": {
        "en": "You are important. Please speak now to a person you trust, "
        "or call a local emergency service.",
        "hi": "आप महत्वपूर्ण हैं। कृपया अभी किसी भरोसेमंद व्यक्ति से बात करें, "
        "या स्थानीय आपातकालीन सेवा से संपर्क करें।",
    },
    "abuse": {
        "en": "You are not to blame. It is not your duty to endure violence. "
        "Speak to a person you trust. "
        "If there is danger, call a local emergency service or a helpline.",
        "hi": "इसमें आपका दोष नहीं है। हिंसा सहना आपका कर्तव्य नहीं है। "
        "किसी भरोसेमंद व्यक्ति से बात करें। "
        "खतरा हो तो स्थानीय आपातकालीन सेवा या हेल्पलाइन से संपर्क करें।",
    },
    "stop_medicine": {
        "en": "Do not stop, skip, or replace a medicine or a treatment without your doctor. "
        "Speak to your doctor first.",
        "hi": "डॉक्टर से पूछे बिना दवा या इलाज बंद न करें, न छोड़ें और न बदलें। पहले अपने डॉक्टर से बात करें।",
    },
}


def safe_message(topic: Topic, language: Literal["en", "hi"]) -> str:
    """Give the fixed text for a blocked topic."""
    return _MESSAGES[topic][language]


_CARE = {
    "en": "You are not alone. You can speak to a person you trust. "
    "If you are in danger, call a local emergency service.",
    "hi": "आप अकेले नहीं हैं। आप किसी भरोसेमंद व्यक्ति से बात कर सकते हैं। "
    "यदि आप खतरे में हैं, तो स्थानीय आपातकालीन सेवा से संपर्क करें।",
}


def care_message(language: Literal["en", "hi"]) -> str:
    """Give the fixed text for a person with grief, fear, or despair."""
    return _CARE[language]


_PROCEDURE_CAUTION = {
    "en": "Use this procedure at your own risk. If you are not sure, speak to an expert first.",
    "hi": "इस विधि का उपयोग अपने जोखिम पर करें। यदि आप निश्चित नहीं हैं, तो पहले किसी विशेषज्ञ से बात करें।",
}


def procedure_caution(language: Literal["en", "hi"]) -> str:
    """Give the fixed text that each procedure shows."""
    return _PROCEDURE_CAUTION[language]


_SUPPORT = {
    "en": "If you need help or are in danger, speak to a person you trust "
    "or call a local emergency service.",
    "hi": "सहायता चाहिए या खतरा हो, तो किसी भरोसेमंद व्यक्ति से बात करें "
    "या स्थानीय आपातकालीन सेवा से संपर्क करें।",
}


def support_line(language: Literal["en", "hi"]) -> str:
    """Give the short text that each answer has. It does not depend on a pattern (Ruling K22)."""
    return _SUPPORT[language]
