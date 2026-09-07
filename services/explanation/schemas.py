"""
The shape the model must answer in.

Four fields, not one blob, because the reading panel lays them out as four
distinct movements — the idea, the story, the mapping, the one line. Asking the
model for prose and then splitting it in the client would make the layout
depend on the model's formatting habits, which is exactly the coupling the
structured output is here to avoid.
"""

from pydantic import BaseModel, Field


class ExplanationResponse(BaseModel):
    """A selected passage, re-taught as a story.

    The field descriptions are not documentation — they are sent to the model
    as the schema, so they are written as instructions and carry the length
    budget. This is what keeps answers short without a second "be brief" rule
    in the prompt that the model can weigh against everything else.
    """

    title: str = Field(
        description=(
            "A short, plain-language name for the idea being explained. "
            "Five words at most. Not a restatement of the selected text."
        )
    )
    core_idea: str = Field(
        description=(
            "What the passage is actually saying, in one or two short "
            "sentences of everyday language. No jargon."
        )
    )
    story: str = Field(
        description=(
            "ONE short story or analogy from ordinary life that makes the idea "
            "intuitive. Exactly one — do not offer a second alternative "
            "analogy; developing a single one further always teaches better "
            "than listing two. At most 120 words, in one or two short "
            "paragraphs separated by a blank line. Use a familiar situation, "
            "object, place or person. It must carry the same RELATIONSHIP as "
            "the original idea, not merely the same topic. Do not explain the "
            "mapping here — that belongs in the connection field. "
            "EXCEPTION: if the selected text is already plain enough that an "
            "analogy would add nothing, do not invent one. Give two or three "
            "sentences of concrete detail about the real thing instead. "
            "Dressing up an already-clear sentence wastes the reader's time "
            "and makes them doubt they had understood it."
        )
    )
    connection: str = Field(
        description=(
            "How the story maps back onto the original concept, naming which "
            "part of the story stands for which part of the idea, and why the "
            "analogy holds. Two to four sentences."
        )
    )
    takeaway: str = Field(
        description="The whole idea in one simple sentence a reader will remember."
    )
