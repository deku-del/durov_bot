"""Контракты данных и строгая валидация решений Zoan.

Модуль гарантирует, что любой JSON от LLM соответствует схеме:
запрещены неизвестные инструменты, лишние поля и нелогичные даты.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _none_to_empty_list(value: Any) -> Any:
    return [] if value is None else value


def _none_to_empty_str(value: Any) -> Any:
    return "" if value is None else value


def _normalize_action(value: Any) -> Any:
    # Сохраняем обратную совместимость со старым названием clarify как deprecated alias.
    if isinstance(value, str) and value.strip() == "clarify":
        return "ask_clarification"
    return value


SafeStrList = Annotated[list[str], BeforeValidator(_none_to_empty_list)]
SafeStr = Annotated[str, BeforeValidator(_none_to_empty_str)]

ActionType = Annotated[
    Literal["answer", "ask_clarification", "toolcall", "escalate"],
    BeforeValidator(_normalize_action),
]
ToolName = Literal[
    "search_apartments",
    "get_apartment",
    "check_availability",
    "calculate_price",
    "search_faq",
    "create_lead",
    "escalate",
]
SortType = Literal["recommended", "price_asc", "price_desc", "rating_desc"]
PreferredContactType = Literal["telegram", "phone", "whatsapp"]
UrgencyType = Literal["low", "normal", "high", "emergency"]


class SearchApartmentsArgs(BaseModel):
    # extra="forbid" защищает от галлюцинаций LLM: модель не сможет прокинуть
    # произвольные/недокументированные поля в бэкенд-обработчик.
    # str_strip_whitespace=True не даёт пустым строкам вроде "   " пройти min_length=1.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    city: str = Field(min_length=1)
    check_in: date | None = None
    check_out: date | None = None
    guests: int | None = Field(default=None, ge=1, le=50)
    rooms_min: int | None = Field(default=None, ge=1, le=20)
    rooms_max: int | None = Field(default=None, ge=1, le=20)
    price_max_per_night: int | None = Field(default=None, ge=1)
    districts: list[str] | None = None
    amenities: list[str] | None = None
    sort: SortType | None = None

    @model_validator(mode="after")
    def validate_dates_and_rooms(self) -> SearchApartmentsArgs:
        # Проверяем логику диапазонов на уровне схемы, чтобы отсечь невозможные
        # фильтры до обращения к базе/каталогу.
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        if self.rooms_min and self.rooms_max and self.rooms_max < self.rooms_min:
            raise ValueError("rooms_max must be >= rooms_min")
        return self


class GetApartmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    apartment_id: str = Field(min_length=1)


class CheckAvailabilityArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    apartment_id: str = Field(min_length=1)
    check_in: date
    check_out: date
    guests: int | None = Field(default=None, ge=1, le=50)

    @model_validator(mode="after")
    def validate_dates(self) -> CheckAvailabilityArgs:
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        return self


class CalculatePriceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    apartment_id: str = Field(min_length=1)
    check_in: date
    check_out: date
    guests: int = Field(ge=1, le=50)
    promo_code: str | None = None
    extras: list[str] | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> CalculatePriceArgs:
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        return self


class SearchFaqArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1)
    apartment_id: str | None = None


class CreateLeadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(min_length=1)
    name: str | None = None
    phone: str | None = None
    preferred_contact: PreferredContactType | None = None
    apartment_id: str | None = None
    check_in: date | None = None
    check_out: date | None = None
    guests: int | None = Field(default=None, ge=1, le=50)
    budget_per_night: int | None = Field(default=None, ge=1)
    notes: str | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> CreateLeadArgs:
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            raise ValueError("check_out must be after check_in")
        return self


class EscalateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1)
    urgency: UrgencyType | None = None
    summary: str | None = None


TOOL_ARG_SCHEMAS: dict[ToolName, type[BaseModel]] = {
    "search_apartments": SearchApartmentsArgs,
    "get_apartment": GetApartmentArgs,
    "check_availability": CheckAvailabilityArgs,
    "calculate_price": CalculatePriceArgs,
    "search_faq": SearchFaqArgs,
    "create_lead": CreateLeadArgs,
    "escalate": EscalateArgs,
}


class ToolCall(BaseModel):
    # extra="forbid" не даёт модели добавить к вызову лишние служебные ключи.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)

    def parse_arguments(self) -> BaseModel:
        """Выбирает Pydantic-схему по имени инструмента и валидирует его аргументы."""
        schema = TOOL_ARG_SCHEMAS[self.name]
        return schema.model_validate(self.arguments)


class ExtractedParameters(BaseModel):
    # Здесь используем extra="ignore", так как это информационный снимок для контекста,
    # а не исполняемый вызов инструмента — лишнее поле не должно ронять весь ответ.
    model_config = ConfigDict(extra="ignore")

    city: str | None = None
    districts: SafeStrList = Field(default_factory=list)
    check_in: str | None = None
    check_out: str | None = None
    guests: int | None = None
    rooms_min: int | None = None
    rooms_max: int | None = None
    price_max_per_night: int | None = None
    amenities: SafeStrList = Field(default_factory=list)
    apartment_id: str | None = None
    budget_per_night: int | None = None
    promo_code: str | None = None
    extras: SafeStrList = Field(default_factory=list)
    name: str | None = None
    phone: str | None = None
    preferred_contact: str | None = None
    notes: str | None = None


class ZoanDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: ActionType
    reply: SafeStr = ""
    clarify_questions: SafeStrList = Field(default_factory=list)
    tool: ToolCall | None = None
    extracted_parameters: ExtractedParameters = Field(default_factory=ExtractedParameters)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    needs_human: bool = False

    @model_validator(mode="after")
    def validate_action_consistency(self) -> ZoanDecision:
        # Гарантируем целостность контракта: нельзя вернуть toolcall без инструмента
        # или escalate без вызова одноимённого инструмента, а аргументы валидируем сразу
        # на этапе парсинга, чтобы не допустить невалидный вызов до бизнес-логики.
        if self.action in ("answer", "ask_clarification"):
            # Гарантируем, что при текстовом ответе/уточнении не останется случайного tool.
            self.tool = None
        if self.action == "toolcall" and self.tool is None:
            raise ValueError("tool must be provided when action is 'toolcall'")
        if self.action == "escalate":
            # Даже если модель при срочной эскалации забыла объект tool, не срываем
            # передачу оператору — автоматически формируем корректный вызов escalate.
            if self.tool is None:
                self.tool = ToolCall(
                    name="escalate",
                    arguments={
                        "reason": self.reply.strip() or "Требуется срочная помощь оператора",
                        "urgency": "high",
                    },
                )
            elif self.tool.name != "escalate":
                raise ValueError("tool.name must be 'escalate' when action is 'escalate'")
            self.needs_human = True
        if self.tool is not None:
            self.tool.parse_arguments()
        return self


# Алиас контракта для совместимости с общей учебной структурой (AgentDecision).
AgentDecision = ZoanDecision
