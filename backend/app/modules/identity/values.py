from typing import Literal

UserStatus = Literal["active", "disabled"]
MembershipRole = Literal["owner", "admin", "analyst", "viewer"]
MembershipStatus = Literal["invited", "active", "suspended"]
