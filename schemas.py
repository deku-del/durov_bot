"""Контракты данных (AgentDecision) и строгая валидация решений Zoan.

Соответствует разделу 5.8 Project Structure.md: плоский JSON с 6 разрешёнными
действиями и строгим запретом произвольных полей (extra="forbid").
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _none_to_empty_list(value: Any) -> Any:
    return [] if value is None else value


def _none_to_empty_str(value: Any) -> Any:
    return "" if value is None else value


SafeStrList = Annotated[list[str], BeforeValidator(_none_to_empty_list)]
SafeStr = Annotated[str, BeforeValidator(_none_to_empty_str)]

ActionType = Literal[
    "check_availability",
    "calculate_price",
    "search_faq",
    "create_lead",
    "ask_clarification",
    "escalate",
]
MissingParameter = Literal[
    "apartment_id",
    "district",
    "address",
    "check_in",
    "check_out",
    "guests",
    "budget_per_night",
    "query",
    "summary",
]
SafeMissingList = Annotated[list[MissingParameter], BeforeValidator(_none_to_empty_list)]
UrgencyType = Literal["low", "normal", "high", "emergency"]

TOOL_ACTIONS: frozenset[str] = frozenset(
    {"check_availability", "calculate_price", "search_faq", "create_lead"}
)

CONTEXT_PARAMETER_KEYS: tuple[str, ...] = (
    "apartment_id",
    "district",
    "address",
    "check_in",
    "check_out",
    "guests",
    "budget_per_night",
    "promo_code",
    "extras",
    "name",
    "phone",
    "preferred_contact",
    "notes",
)


class AgentDecision(BaseModel):
    """Плоский structured-output контракт между LLM и backend-оркестратором."""

    # extra="forbid" защищает от галлюцинаций и попыток пробросить user_id/chat_id/sql_inject.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: ActionType
    reply: SafeStr = ""
    clarify_questions: SafeStrList = Field(default_factory=list)
    missing_parameters: SafeMissingList = Field(default_factory=list)
    apartment_id: str | None = None
    district: str | None = None
    address: str | None = None
    check_in: date | None = None
    check_out: date | None = None
    guests: int | None = Field(default=None, ge=1, le=50)
    query: str | None = None
    summary: str | None = None
    reason: str | None = None
    urgency: UrgencyType | None = None
    name: str | None = None
    phone: str | None = None
    preferred_contact: str | None = None
    notes: str | None = None
    budget_per_night: int | None = Field(default=None, ge=1)
    promo_code: str | None = None
    extras: SafeStrList = Field(default_factory=list)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    needs_human: bool = False

    @model_validator(mode="after")
    def validate_action_requirements(self) -> AgentDecision:
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")

        if self.action == "check_availability":
            if self.apartment_id:
                if not self.check_in or not self.check_out:
                    raise ValueError("check_availability requires apartment_id, check_in, check_out")
            elif self.district or self.address:
                if bool(self.check_in) != bool(self.check_out):
                    raise ValueError(
                        "check_availability requires both check_in and check_out when dates are provided"
                    )
            else:
                raise ValueError("check_availability requires apartment_id or district/address")

        elif self.action == "calculate_price":
            if not self.apartment_id or not self.check_in or not self.check_out or self.guests is None:
                raise ValueError("calculate_price requires apartment_id, check_in, check_out, guests")

        elif self.action == "search_faq":
            if not self.query:
                raise ValueError("search_faq requires query")

        elif self.action == "create_lead":
            if not self.summary:
                raise ValueError("create_lead requires summary")

        elif self.action == "escalate":
            # При экстренной ситуации не срываем эскалацию, если модель забыла reason.
            if not self.reason:
                self.reason = self.reply.strip() or "Требуется срочная помощь оператора"
            self.needs_human = True

        return self

    def action_payload(self) -> dict[str, Any]:
        """Возвращает значимые аргументы текущего действия для дедупликации и логирования."""
        if self.action == "check_availability":
            return {
                "apartment_id": self.apartment_id,
                "district": self.district,
                "address": self.address,
                "check_in": self.check_in.isoformat() if self.check_in else None,
                "check_out": self.check_out.isoformat() if self.check_out else None,
                "guests": self.guests,
            }
        if self.action == "calculate_price":
            return {
                "apartment_id": self.apartment_id,
                "check_in": self.check_in.isoformat() if self.check_in else None,
                "check_out": self.check_out.isoformat() if self.check_out else None,
                "guests": self.guests,
                "promo_code": self.promo_code,
                "extras": list(self.extras),
            }
        if self.action == "search_faq":
            return {"query": self.query, "apartment_id": self.apartment_id}
        if self.action == "create_lead":
            return {
                "summary": self.summary,
                "name": self.name,
                "phone": self.phone,
                "preferred_contact": self.preferred_contact,
                "apartment_id": self.apartment_id,
                "district": self.district,
                "address": self.address,
                "check_in": self.check_in.isoformat() if self.check_in else None,
                "check_out": self.check_out.isoformat() if self.check_out else None,
                "guests": self.guests,
                "budget_per_night": self.budget_per_night,
                "notes": self.notes,
            }
        if self.action == "escalate":
            return {
                "reason": self.reason,
                "urgency": self.urgency,
                "summary": self.summary,
            }
        return {}


# Алиас обратной совместимости.
ZoanDecision = AgentDecision
