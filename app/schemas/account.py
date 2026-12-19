"""Wire contract for the native Apple account flow."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class AppleChallenge(BaseModel):
    state: str
    nonce: str
    expires_at: int


class AppleExchange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    state: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    code: SecretStr = Field(min_length=1, max_length=2048)
    identity_token: SecretStr = Field(min_length=1, max_length=8192)


class AccountAccess(BaseModel):
    access_token: str = Field(repr=False)
    token_type: Literal["Bearer"] = "Bearer"
    expires_at: int


class AccountSelf(BaseModel):
    account_ref: str
    status: Literal["active"] = "active"
