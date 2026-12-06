"""One shape for everything a validator finds.

A problem names where it is (the place inside the model output, written as
``$.objects[0].bbox_xyxy``), a stable code and a message written for the
reader of a repair prompt: it says what is wrong and names nothing of the
inside of the service.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from travelbook.core.errors import ApiError, unprocessable

# How many problems an error answer carries. The rest is counted only: a
# response that is wrong in more places is refused as a whole anyway.
MAX_REPORTED = 50


@dataclass(frozen=True, slots=True)
class Problem:
    path: str
    code: str
    message: str

    def as_json(self) -> dict:
        return {"path": self.path, "code": self.code, "message": self.message}


class Problems:
    """The problems of one output, in the order of the output."""

    def __init__(self) -> None:
        self.items: list[Problem] = []

    def add(self, path: str, code: str, message: str) -> None:
        self.items.append(Problem(path, code, message))

    def extend(self, problems: Iterable[Problem]) -> None:
        self.items.extend(problems)

    def __len__(self) -> int:
        return len(self.items)

    def __iter__(self):
        return iter(self.items)

    def __bool__(self) -> bool:
        return bool(self.items)

    def as_json(self) -> list[dict]:
        return [problem.as_json() for problem in self.items]


def refusal(
    problems: Iterable[Problem],
    *,
    message: str = "The output does not satisfy the contract.",
) -> ApiError:
    """422 ``invalid_contract`` with the problems as details: where, and why.

    The details carry at most ``MAX_REPORTED`` problems and the total count.
    """
    found = list(problems)
    details = {"problems": [problem.as_json() for problem in found[:MAX_REPORTED]]}
    if len(found) > MAX_REPORTED:
        details["omitted"] = len(found) - MAX_REPORTED
    return unprocessable("invalid_contract", message, details)


__all__ = ["MAX_REPORTED", "Problem", "Problems", "refusal"]
