"""JSON の値の型。"""

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
