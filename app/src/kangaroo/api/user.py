"""Whose precedent memory a request uses: the X-User-Id header, or the default user.

The header is not authentication: anyone with the access token can name any user.
It only keeps each user's past decisions apart.
"""

from typing import Annotated

from fastapi import Depends, Header

from kangaroo.models.precedent import DEFAULT_USER


def user_id(
    x_user_id: Annotated[str | None, Header(max_length=64, pattern=r"^[A-Za-z0-9._@-]+$")] = None,
) -> str:
    return x_user_id or DEFAULT_USER


UserIdDep = Annotated[str, Depends(user_id)]
