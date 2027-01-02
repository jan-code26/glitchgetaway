"""Read-only GraphQL API for the game: rooms, leaderboard and the player's own progress.

It never returns answers or hints, and only shows the question of the room the player is in.
"""
from typing import Annotated, Optional

import strawberry
from strawberry.extensions import MaxAliasesLimiter, MaxTokensLimiter

from .models import Room
from .views import _finished_game, _top_runs, get_progress


@strawberry.type(description="A puzzle room, without its question.")
class RoomType:
    id: strawberry.ID
    title: str
    description: str


@strawberry.type(description="The room the player has to solve now.")
class CurrentRoomType(RoomType):
    question: str


@strawberry.type(description="A finished game on the leaderboard.")
class LeaderboardEntry:
    rank: int
    display_name: str
    elapsed_display: str = strawberry.field(description="Time taken, as MM:SS.")
    wrong_guesses: int


@strawberry.type(description="How far the player behind this session cookie has got.")
class Progress:
    solved: int
    total: int
    completed: bool
    current_room: Optional[CurrentRoomType]


@strawberry.type
class Query:
    @strawberry.field(description="All rooms, in the order they are played.")
    def rooms(self) -> list[RoomType]:
        return [
            RoomType(id=room.id, title=room.title, description=room.description)
            for room in Room.objects.all()
        ]

    @strawberry.field(description="The fastest games. Returns at most 10.")
    def leaderboard(
        self,
        limit: Annotated[int, strawberry.argument(description="From 1 to 10.")] = 10,
    ) -> list[LeaderboardEntry]:
        if not 1 <= limit <= 10:
            raise ValueError("limit must be between 1 and 10.")
        return [
            LeaderboardEntry(
                rank=rank,
                display_name=run['display_name'],
                elapsed_display=run['elapsed_display'],
                wrong_guesses=run['total_attempts'],
            )
            for rank, run in enumerate(_top_runs()[:limit], start=1)
        ]

    @strawberry.field(description="The player's current or last finished game, or null if there is none.")
    def progress(self, info: strawberry.Info) -> Optional[Progress]:
        request = info.context.request
        room = Room.objects.filter(id=request.session.get('current_room_id')).first()
        if room:
            counts = get_progress(request)
            return Progress(
                solved=counts['solved'],
                total=counts['total'],
                completed=False,
                current_room=CurrentRoomType(
                    id=room.id,
                    title=room.title,
                    description=room.description,
                    question=room.puzzle_question,
                ),
            )
        if _finished_game(request):
            total = Room.objects.count()
            return Progress(solved=total, total=total, completed=True, current_room=None)
        return None


# The limits stop one request from asking for the same data thousands of times.
schema = strawberry.Schema(
    query=Query,
    extensions=[
        lambda: MaxAliasesLimiter(max_alias_count=10),
        lambda: MaxTokensLimiter(max_token_count=1000),
    ],
)
