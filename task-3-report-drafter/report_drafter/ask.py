"""A model call that returns a pydantic object and also says which model answered.

kcommon's chat_json drops the Reply, but the check report must name the drafter and the checker.
"""
from typing import Sequence, Tuple, Type, TypeVar

from pydantic import BaseModel, ValidationError

from kcommon import llm

T = TypeVar("T", bound=BaseModel)


def ask_json(system: str, user: str, schema: Type[T], *, label: str, slots: Sequence[str]) -> Tuple[T, llm.Reply]:
    """One repair attempt, then LLMError."""
    problem = ""
    for _ in range(2):
        ask = user if not problem else (
            f"{user}\n\nYour previous reply was rejected: {problem}\nReply again with only the JSON object.")
        reply = llm.chat(system, ask, label=label, slots=slots, json_mode=True)
        try:
            return schema.model_validate(llm.parse_json(reply.text)), reply
        except ValidationError as e:
            problem = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
        except ValueError as e:
            problem = str(e)[:200]
    raise llm.LLMError(f"The model did not return valid JSON for {label}: {problem}")
