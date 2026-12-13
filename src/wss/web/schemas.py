"""Request-Bodies der JSON-API."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class AudienceRef(BaseModel):
    type: Literal["group", "team"]
    id: str


class RequestBody(BaseModel):
    kind: Literal["knowledge", "share", "tool", "skill", "connector"] = "knowledge"
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    justification: str = Field(default="", max_length=2000)
    audience: list[AudienceRef] = Field(default_factory=list)
    target_type: Optional[Literal["model", "skill"]] = None  # share
    target_id: Optional[str] = Field(default=None, max_length=256)  # share
    tool_id: Optional[str] = Field(default=None, max_length=64)  # tool
    skill_id: Optional[str] = Field(default=None, max_length=64)  # skill: ID der freigegebenen Kopie
    source_skill_id: Optional[str] = Field(default=None, max_length=256)  # skill: eigener Skill als Quelle
    content: Optional[str] = None  # tool: Code, skill: SKILL.md (ohne Quelle); Größe über Valves begrenzt
    connector_key: Optional[str] = Field(default=None, max_length=300)  # connector: Katalogschlüssel


class ConnectorMetaBody(BaseModel):
    key: str = Field(max_length=300)
    route: Literal["direct", "litellm", "other", ""] = ""
    owner: str = Field(default="", max_length=200)
    data_class: str = Field(default="", max_length=100)
    notes: str = Field(default="", max_length=2000)
    requestable: bool = True
    hidden: bool = False


class ResponsibilityBody(BaseModel):
    scope_type: Literal["group", "connector"]
    scope_id: str = Field(max_length=300)
    approver_group_id: str = Field(default="", max_length=300)  # leer = zentrale Regel


class DecisionBody(BaseModel):
    comment: str = Field(default="", max_length=2000)
    audience: Optional[list[AudienceRef]] = None  # nur einschränken; erweitern nur Admins
    confirm: bool = False  # Skills: alle Dateien und Hinweise geprüft (CONFIRM_KINDS)


class AnalyzeBody(BaseModel):
    content: str


class SkillAnalyzeBody(BaseModel):
    content: Optional[str] = None
    source_skill_id: Optional[str] = None
