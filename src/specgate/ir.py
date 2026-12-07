"""Strongly-typed Functional Spec IR for frontend/backend applications."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class FieldSpec(BaseModel):
    type: Literal["int", "bool", "enum"]
    values: list[str] | None = None
    min: int | None = None
    max: int | None = None
    initial: int | bool | str | None = None

    @model_validator(mode="after")
    def validate_field(self) -> FieldSpec:
        if self.type == "enum":
            if not self.values:
                raise ValueError("enum field requires non-empty `values`")
            if self.initial is not None and self.initial not in self.values:
                raise ValueError(f"initial value {self.initial!r} not in enum values {self.values}")
        elif (
            self.type == "int"
            and self.min is not None
            and self.max is not None
            and self.min > self.max
        ):
            raise ValueError(f"min ({self.min}) > max ({self.max})")
        return self


class ErrorSpec(BaseModel):
    code: str
    when: str
    http: int = 400


class ApiBinding(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    path: str
    idempotency_key: bool = False


class ActionSpec(BaseModel):
    name: str
    actors: list[str]
    inputs: dict[str, FieldSpec] = Field(default_factory=dict)
    precondition: list[str] = Field(default_factory=list)
    effects: dict[str, str] = Field(default_factory=dict)
    errors: list[ErrorSpec] = Field(default_factory=list)
    api: ApiBinding | None = None


class ControlSpec(BaseModel):
    name: str
    action: str
    visible_when: str
    disabled_when: str | None = None
    lock_on_submit: bool = True
    on_error: dict[str, str] = Field(default_factory=dict)


class ViewSpec(BaseModel):
    name: str
    route: str
    bindings: dict[str, str] = Field(default_factory=dict)
    controls: list[ControlSpec] = Field(default_factory=list)


class SpecIR(BaseModel):
    name: str
    source_prd: str | None = None
    actors: list[str]
    state: dict[str, FieldSpec]
    invariants: list[str] = Field(default_factory=list)
    actions: list[ActionSpec]
    views: list[ViewSpec] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: str | Path) -> SpecIR:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(raw)

    def get_action(self, name: str) -> ActionSpec:
        for action in self.actions:
            if action.name == name:
                return action
        raise KeyError(f"Unknown action: {name}")

    def enum_constants(self) -> set[str]:
        consts: set[str] = set(self.actors)
        for field in self.state.values():
            if field.type == "enum" and field.values:
                consts.update(field.values)
        for action in self.actions:
            for field in action.inputs.values():
                if field.type == "enum" and field.values:
                    consts.update(field.values)
        return consts
