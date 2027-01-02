from django.conf import settings
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone
from django.core.management import call_command

import json
import os
import runpy
from io import StringIO
from unittest import skipIf
from unittest.mock import patch

from .models import GameSession, GeneratedPuzzle, Room
from .schema import schema
from .services.puzzle_generation import generate_and_store_puzzles
from .views import LEADERBOARD_CACHE_KEY
from glitchgetaway import settings as project_settings

# Tests use memory for the cache, so they need no Redis and never touch a real one.
LOCAL_CACHE = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class SmokeTests(TestCase):
    """Minimal smoke tests to verify key routes return expected status codes."""

    def setUp(self):
        self.room = Room.objects.create(
            order=1,
            title="Test Room",
            description="A test room",
            puzzle_question="What is 1+1?",
            puzzle_answer="2",
            hint="Think about basic arithmetic.",
        )

    def test_health_check(self):
        response = self.client.get(reverse("health_check"))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {"status": "ok"})

    def test_portfolio_page(self):
        response = self.client.get(reverse("portfolio"))
        self.assertEqual(response.status_code, 200)

    def test_guide_page(self):
        """The guide opens without starting a game, and has every section its contents list."""
        response = self.client.get(reverse("guide"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(GameSession.objects.count(), 0)
        for section in ("play", "request", "build", "run", "api", "next"):
            self.assertContains(response, f'href="#{section}"', count=1)
            self.assertContains(response, f'<section id="{section}">', count=1)

    def test_pages_link_to_the_guide(self):
        for page in ("portfolio", "room"):
            self.assertContains(self.client.get(reverse(page)), f'href="{reverse("guide")}"')

    def test_home_redirects_to_room(self):
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, reverse("room"), fetch_redirect_response=False)

    def test_room_view_get(self):
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()
        response = self.client.get(reverse("room"))
        self.assertEqual(response.status_code, 200)

    def test_room_view_correct_answer(self):
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()
        response = self.client.post(reverse("room"), {"answer": "2"})
        # No next room → redirect to success
        self.assertRedirects(response, reverse("success"), fetch_redirect_response=False)

    def test_room_view_wrong_answer(self):
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()
        response = self.client.post(reverse("room"), {"answer": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Incorrect")

    def test_success_view_without_a_finished_game_goes_back_to_the_game(self):
        response = self.client.get(reverse("success"))
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)

    def test_visitor_without_cookies_reaches_the_first_room(self):
        """Link previews and crawlers don't keep cookies, which used to loop them forever."""
        response = self.client.get(reverse("home"))
        self.client.cookies.clear()
        response = self.client.get(response.url)
        self.assertContains(response, "What is 1+1?")

    def test_answer_sent_after_the_session_expired_starts_a_new_game(self):
        response = self.client.post(reverse("room"), {"answer": "2"})
        self.assertRedirects(response, reverse("room"), fetch_redirect_response=False)
        self.assertEqual(self.client.session["current_room_id"], self.room.id)
        self.assertEqual(GameSession.objects.get().total_attempts, 0)


class AlternateAnswersTests(TestCase):
    """Tests for the multiple-accepted-answers feature."""

    def setUp(self):
        self.room = Room.objects.create(
            order=1,
            title="JS Room",
            description="JS puzzle",
            puzzle_question="Declare a variable in JS",
            puzzle_answer="var",
            alternate_answers="let, const",
            hint="var, let, or const all work.",
        )

    def test_primary_answer_accepted(self):
        self.assertTrue(self.room.is_answer_correct("var"))

    def test_alternate_answer_let_accepted(self):
        self.assertTrue(self.room.is_answer_correct("let"))

    def test_alternate_answer_const_accepted(self):
        self.assertTrue(self.room.is_answer_correct("const"))

    def test_wrong_answer_rejected(self):
        self.assertFalse(self.room.is_answer_correct("function"))

    def test_alternate_answer_case_insensitive(self):
        self.assertTrue(self.room.is_answer_correct("LET"))
        self.assertTrue(self.room.is_answer_correct("CONST"))

    def test_curly_quotes_count_as_straight_quotes(self):
        room = Room.objects.create(
            order=2,
            title="Python Room",
            description="Python puzzle",
            puzzle_question="Print Hello World",
            puzzle_answer='print("Hello World")',
            alternate_answers="print('Hello World')",
        )
        for answer in ("print(“Hello World”)", "print(‘Hello World’)", "print(’Hello World’)"):
            with self.subTest(answer=answer):
                session = self.client.session
                session["current_room_id"] = room.id
                session.save()
                response = self.client.post(reverse("room"), {"answer": answer})
                self.assertRedirects(response, reverse("success"), fetch_redirect_response=False)
        self.assertFalse(room.is_answer_correct("print(Hello World)"))

    def test_room_view_alternate_answer_redirects(self):
        """Submitting an alternate answer should advance to the next room (or success)."""
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()
        response = self.client.post(reverse("room"), {"answer": "let"})
        self.assertRedirects(response, reverse("success"), fetch_redirect_response=False)


class RoomOrderingTests(TestCase):
    """Tests for explicit room ordering."""

    def setUp(self):
        self.room1 = Room.objects.create(order=1, title="Room A", description="A",
                                         puzzle_question="Q", puzzle_answer="a")
        self.room2 = Room.objects.create(order=2, title="Room B", description="B",
                                         puzzle_question="Q", puzzle_answer="b")

    def test_rooms_ordered_by_order_field(self):
        rooms = list(Room.objects.all())
        self.assertEqual(rooms[0], self.room1)
        self.assertEqual(rooms[1], self.room2)

    def test_correct_answer_advances_to_next_ordered_room(self):
        session = self.client.session
        session["current_room_id"] = self.room1.id
        session.save()
        self.client.post(reverse("room"), {"answer": "a"})
        session = self.client.session
        self.assertEqual(session["current_room_id"], self.room2.id)

    def _play(self):
        """Solve every room, and return the titles in the order they were played."""
        self.client.get(reverse("home"))
        played = []
        while True:
            room = Room.objects.get(id=self.client.session["current_room_id"])
            played.append(room.title)
            response = self.client.post(reverse("room"), {"answer": room.puzzle_answer})
            if response.url == reverse("success"):
                return played
            self.assertLessEqual(len(played), Room.objects.count(), "a room was played twice")

    def test_rooms_that_share_an_order_number_are_all_played(self):
        for title in ("Room C", "Room D"):
            Room.objects.create(order=2, title=title, description="D",
                                puzzle_question="Q", puzzle_answer="a")
        self.assertEqual(self._play(), ["Room A", "Room B", "Room C", "Room D"])

    def test_progress_counts_rooms_that_share_an_order_number(self):
        last = Room.objects.create(order=2, title="Room C", description="C",
                                   puzzle_question="Q", puzzle_answer="c")
        session = self.client.session
        session["current_room_id"] = last.id
        session.save()
        self.assertContains(self.client.get(reverse("room")), "2/3")

    @override_settings(ADMIN_PASSWORD="escape42")
    def test_uploaded_rooms_without_an_order_go_last_and_are_all_played(self):
        self.client.post(reverse("admin_terminal"), {"admin_code": "escape42"})
        rooms = [
            {"title": title, "description": "D", "puzzle_question": "Q", "puzzle_answer": "a"}
            for title in ("New 1", "New 2")
        ]
        self.client.post(reverse("admin_upload_rooms"), {"room_data": json.dumps(rooms)})
        self.assertEqual(self._play(), ["Room A", "Room B", "New 1", "New 2"])

    @override_settings(ADMIN_PASSWORD="escape42")
    def test_add_room_form_suggests_the_last_position(self):
        self.client.post(reverse("admin_terminal"), {"admin_code": "escape42"})
        self.assertContains(self.client.get(reverse("admin_add_room")), 'name="order" class="terminal-input" value="3"')


class UserAuthTests(TestCase):
    """Tests for user registration, login, and logout."""

    def setUp(self):
        Room.objects.create(order=1, title="R", description="D",
                            puzzle_question="Q", puzzle_answer="a")

    def test_register_page_loads(self):
        response = self.client.get(reverse("register"))
        self.assertEqual(response.status_code, 200)

    def test_login_page_loads(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)

    def test_register_creates_user_and_redirects(self):
        response = self.client.post(reverse("register"),
                                    {"username": "newplayer", "password": "escape-room-26"})
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertTrue(User.objects.filter(username="newplayer").exists())

    def test_register_refuses_weak_passwords(self):
        cases = {
            "1": "too short",
            "password": "too common",
            "80231964": "entirely numeric",
            "newplayer1": "too similar to the username",
        }
        for password, reason in cases.items():
            with self.subTest(password=password):
                response = self.client.post(reverse("register"),
                                            {"username": "newplayer", "password": password})
                self.assertContains(response, reason)
                self.assertFalse(User.objects.exists())

    def test_register_duplicate_username_shows_error(self):
        User.objects.create_user(username="taken", password="x")
        response = self.client.post(reverse("register"),
                                    {"username": "taken", "password": "y"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already taken")

    def test_login_valid_credentials_redirects(self):
        User.objects.create_user(username="player1", password="pass1")
        response = self.client.post(reverse("login"),
                                    {"username": "player1", "password": "pass1"})
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)

    def test_login_invalid_credentials_shows_error(self):
        response = self.client.post(reverse("login"),
                                    {"username": "nobody", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid credentials")

    def test_logout_redirects_to_portfolio(self):
        User.objects.create_user(username="p", password="p")
        self.client.login(username="p", password="p")
        response = self.client.get(reverse("logout"))
        self.assertRedirects(response, reverse("portfolio"), fetch_redirect_response=False)

    def test_authenticated_user_redirected_away_from_register(self):
        User.objects.create_user(username="already", password="here")
        self.client.login(username="already", password="here")
        response = self.client.get(reverse("register"))
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)


@override_settings(CACHES=LOCAL_CACHE)
class GameSessionTests(TestCase):
    """Tests for GameSession creation and finalisation."""

    def setUp(self):
        cache.clear()
        self.room = Room.objects.create(order=1, title="T", description="D",
                                        puzzle_question="Q", puzzle_answer="ans")

    def test_game_session_created_on_home(self):
        self.client.get(reverse("home"))
        self.assertEqual(GameSession.objects.count(), 1)

    def test_game_session_linked_to_user(self):
        user = User.objects.create_user(username="gamer", password="pw")
        self.client.login(username="gamer", password="pw")
        self.client.get(reverse("home"))
        gs = GameSession.objects.first()
        self.assertEqual(gs.user, user)
        self.assertEqual(gs.display_name, "gamer")

    def test_wrong_answer_increments_total_attempts(self):
        self.client.get(reverse("home"))
        gs = GameSession.objects.first()
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()
        self.client.post(reverse("room"), {"answer": "wrong"})
        gs.refresh_from_db()
        self.assertEqual(gs.total_attempts, 1)

    def test_success_finalises_game_session(self):
        self.client.get(reverse("home"))
        gs = GameSession.objects.first()
        session = self.client.session
        session["current_room_id"] = self.room.id
        session["game_session_id"] = gs.id
        session.save()
        self.client.post(reverse("room"), {"answer": "ans"})
        self.client.get(reverse("success"))
        gs.refresh_from_db()
        self.assertTrue(gs.completed)
        self.assertIsNotNone(gs.finished_at)

    def _finish_game(self):
        self.client.get(reverse("home"))
        self.client.post(reverse("room"), {"answer": "ans"})
        return self.client.get(reverse("success"))

    def test_finishing_a_game_keeps_the_player_logged_in(self):
        user = User.objects.create_user(username="gamer", password="pw")
        self.client.force_login(user)
        for run in (1, 2):
            self.assertContains(self._finish_game(), "gamer")
            self.assertEqual(GameSession.objects.filter(user=user, completed=True).count(), run)

    def test_pressing_enter_twice_on_the_last_answer_still_shows_the_result(self):
        self.client.get(reverse("home"))
        self.client.post(reverse("room"), {"answer": "ans"})
        response = self.client.post(reverse("room"), {"answer": ""})
        self.assertRedirects(response, reverse("success"))
        self.assertEqual(GameSession.objects.get().total_attempts, 0)

    def test_reloading_the_success_page_keeps_the_result(self):
        self._finish_game()
        self.assertContains(self.client.get(reverse("success")), "MISSION STATS")
        self.assertEqual(GameSession.objects.count(), 1)

    def test_opening_the_success_page_does_not_finish_the_game(self):
        self.client.get(reverse("home"))
        self.client.get(reverse("success"))
        self.assertFalse(GameSession.objects.get().completed)
        self.assertContains(self.client.get(reverse("leaderboard")), "No completions yet")

    def test_elapsed_display_format(self):
        gs = GameSession(
            started_at=timezone.now() - timezone.timedelta(seconds=125),
            finished_at=timezone.now(),
            completed=True,
        )
        # elapsed ≈ 125 s → 02:05
        self.assertEqual(gs.elapsed_display, "02:05")

    def test_elapsed_display_none_when_not_finished(self):
        gs = GameSession(started_at=timezone.now(), completed=False)
        self.assertEqual(gs.elapsed_display, "--:--")


@override_settings(CACHES=LOCAL_CACHE)
class LeaderboardTests(TestCase):
    """Tests for the leaderboard view."""

    def setUp(self):
        cache.clear()
        Room.objects.create(order=1, title="R", description="D",
                            puzzle_question="Q", puzzle_answer="a")

    def _make_session(self, name, elapsed_secs, attempts=0):
        start = timezone.now() - timezone.timedelta(seconds=elapsed_secs)
        return GameSession.objects.create(
            display_name=name,
            started_at=start,
            finished_at=timezone.now(),
            total_attempts=attempts,
            completed=True,
        )

    def test_leaderboard_page_loads(self):
        response = self.client.get(reverse("leaderboard"))
        self.assertEqual(response.status_code, 200)

    def test_leaderboard_shows_completed_sessions(self):
        self._make_session("alice", 60)
        self._make_session("bob", 90)
        response = self.client.get(reverse("leaderboard"))
        self.assertContains(response, "alice")
        self.assertContains(response, "bob")

    def test_leaderboard_ordered_fastest_first(self):
        self._make_session("slow", 300)
        self._make_session("fast", 30)
        response = self.client.get(reverse("leaderboard"))
        content = response.content.decode()
        self.assertLess(content.index("fast"), content.index("slow"))

    def test_leaderboard_command_in_room_redirects(self):
        session = self.client.session
        room = Room.objects.first()
        session["current_room_id"] = room.id
        session.save()
        response = self.client.post(reverse("room"), {"answer": "leaderboard"})
        self.assertRedirects(response, reverse("leaderboard"), fetch_redirect_response=False)

    def test_success_view_shows_rank(self):
        self._make_session("other", 30)  # faster player already in board
        room = Room.objects.first()
        self.client.get(reverse("home"))
        gs = GameSession.objects.latest('id')
        session = self.client.session
        session["current_room_id"] = room.id
        session["game_session_id"] = gs.id
        session.save()
        self.client.post(reverse("room"), {"answer": "a"})
        response = self.client.get(reverse("success"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "rank")


@override_settings(CACHES=LOCAL_CACHE)
class LeaderboardCacheTests(TestCase):
    """The leaderboard is cached, and finishing a game clears it."""

    def setUp(self):
        cache.clear()
        Room.objects.create(order=1, title="R", description="D",
                            puzzle_question="Q", puzzle_answer="a")

    def _finished_run(self, name):
        now = timezone.now()
        return GameSession.objects.create(
            display_name=name,
            started_at=now - timezone.timedelta(seconds=65),
            finished_at=now,
            total_attempts=2,
            completed=True,
        )

    def _leaderboard(self):
        return self.client.get(reverse("leaderboard"))

    def test_first_request_fills_the_cache(self):
        self._finished_run("alice")
        self.assertIsNone(cache.get(LEADERBOARD_CACHE_KEY))
        self._leaderboard()
        self.assertEqual(
            cache.get(LEADERBOARD_CACHE_KEY),
            [{"display_name": "alice", "elapsed_display": "01:05", "total_attempts": 2}],
        )

    def test_second_request_is_served_from_the_cache(self):
        self._finished_run("alice")
        self._leaderboard()
        self._finished_run("bob")  # straight to the database, so the cache isn't cleared
        with self.assertNumQueries(0):
            response = self._leaderboard()
        self.assertContains(response, "alice")
        self.assertNotContains(response, "bob")

    def test_empty_leaderboard_is_cached(self):
        self._leaderboard()
        with self.assertNumQueries(0):
            self.assertContains(self._leaderboard(), "No completions yet")

    def test_cached_leaderboard_expires(self):
        with patch.object(cache, "set", wraps=cache.set) as cache_set:
            self._leaderboard()
        cache_set.assert_called_once_with(LEADERBOARD_CACHE_KEY, [], 30)

    def test_finishing_a_game_clears_the_cache(self):
        self._leaderboard()
        self.client.force_login(User.objects.create_user(username="carol", password="pw"))
        self.client.get(reverse("home"))
        self.client.post(reverse("room"), {"answer": "wrong"})
        self.assertIsNotNone(cache.get(LEADERBOARD_CACHE_KEY))
        self.client.post(reverse("room"), {"answer": "a"})
        self.assertIsNone(cache.get(LEADERBOARD_CACHE_KEY))
        self.assertContains(self._leaderboard(), "carol")


class CacheSettingsTests(TestCase):
    """REDIS_URL decides which cache the site uses."""

    def _caches(self, redis_url):
        with patch.dict(os.environ, {"REDIS_URL": redis_url}):
            return runpy.run_path(project_settings.__file__)["CACHES"]

    def test_redis_url_turns_on_redis(self):
        default = self._caches("redis://localhost:6379/0")["default"]
        self.assertEqual(default["BACKEND"], "django_redis.cache.RedisCache")
        self.assertEqual(default["LOCATION"], "redis://localhost:6379/0")

    def test_without_redis_url_the_cache_is_in_memory(self):
        self.assertEqual(self._caches(""), LOCAL_CACHE)

    def test_leaderboard_still_loads_when_redis_is_down(self):
        GameSession.objects.create(display_name="alice", finished_at=timezone.now(), completed=True)
        with override_settings(CACHES=self._caches("redis://127.0.0.1:1/0")):  # nothing listens here
            self.assertContains(self.client.get(reverse("leaderboard")), "alice")


@override_settings(CACHES=LOCAL_CACHE)
class GraphQLTests(TestCase):
    """The read-only GraphQL API."""

    def setUp(self):
        cache.clear()
        # Created out of order, to check that the API returns them in playing order.
        for order, name in ((2, "Second"), (1, "First")):
            Room.objects.create(order=order, title=name, description=f"{name} description",
                                puzzle_question=f"{name} question", puzzle_answer=f"{name} answer",
                                hint=f"{name} hint")

    def _post(self, query, client=None, **variables):
        response = (client or self.client).post(
            reverse("graphql"),
            {"query": query, "variables": variables},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _query(self, query, **variables):
        result = self._post(query, **variables)
        self.assertNotIn("errors", result)
        return result["data"]

    def _finished_run(self, name, seconds):
        now = timezone.now()
        GameSession.objects.create(
            display_name=name, started_at=now - timezone.timedelta(seconds=seconds),
            finished_at=now, total_attempts=2, completed=True,
        )

    def test_rooms_come_in_playing_order(self):
        rooms = self._query("{ rooms { title description } }")["rooms"]
        self.assertEqual(rooms, [
            {"title": "First", "description": "First description"},
            {"title": "Second", "description": "Second description"},
        ])

    def test_answers_hints_and_other_questions_are_not_in_the_schema(self):
        self.assertNotIn("answer", schema.as_str().lower())
        self.assertNotIn("hint:", schema.as_str().lower())
        for field in ("question", "puzzleAnswer", "hint"):
            result = self._post("{ rooms { %s } }" % field)
            self.assertIn("Cannot query field", result["errors"][0]["message"])

    def test_leaderboard_is_ranked_and_limited(self):
        self._finished_run("slow", 300)
        self._finished_run("fast", 65)
        query = """query Top($limit: Int!) {
            leaderboard(limit: $limit) { rank displayName elapsedDisplay wrongGuesses }
        }"""
        self.assertEqual(self._query(query, limit=1)["leaderboard"], [
            {"rank": 1, "displayName": "fast", "elapsedDisplay": "01:05", "wrongGuesses": 2},
        ])
        names = [run["displayName"] for run in self._query(query, limit=10)["leaderboard"]]
        self.assertEqual(names, ["fast", "slow"])

    def test_leaderboard_uses_the_cache(self):
        self._query("{ leaderboard { rank } }")
        with self.assertNumQueries(0):
            self._query("{ leaderboard { rank } }")

    def test_leaderboard_limit_is_checked(self):
        for limit in (0, 11, -1):
            result = self._post("{ leaderboard(limit: %d) { rank } }" % limit)
            self.assertEqual(result["errors"][0]["message"], "limit must be between 1 and 10.")

    PROGRESS = "{ progress { solved total completed currentRoom { title question } } }"

    def test_progress_is_null_before_a_game(self):
        self.assertIsNone(self._query(self.PROGRESS)["progress"])

    def test_progress_follows_the_game(self):
        self.client.get(reverse("home"))
        self.assertEqual(self._query(self.PROGRESS)["progress"], {
            "solved": 0, "total": 2, "completed": False,
            "currentRoom": {"title": "First", "question": "First question"},
        })
        self.client.post(reverse("room"), {"answer": "first answer"})
        progress = self._query(self.PROGRESS)["progress"]
        self.assertEqual((progress["solved"], progress["currentRoom"]["title"]), (1, "Second"))
        self.client.post(reverse("room"), {"answer": "second answer"})
        self.assertEqual(self._query(self.PROGRESS)["progress"], {
            "solved": 2, "total": 2, "completed": True, "currentRoom": None,
        })

    def test_progress_belongs_to_one_player(self):
        self.client.get(reverse("home"))
        self.assertIsNone(self._post(self.PROGRESS, client=Client())["data"]["progress"])

    def test_queries_work_without_a_csrf_token(self):
        result = self._post("{ rooms { title } }", client=Client(enforce_csrf_checks=True))
        self.assertEqual(len(result["data"]["rooms"]), 2)

    def test_api_is_read_only(self):
        self.assertIsNone(schema.get_type_by_name("Mutation"))

    def test_repeating_a_field_many_times_is_refused(self):
        aliases = " ".join(f"r{i}: rooms {{ id }}" for i in range(11))
        with self.assertNumQueries(0):
            self.assertIn("errors", self._post("{ %s }" % aliases))

    def test_graphiql_opens_in_a_browser(self):
        response = self.client.get(reverse("graphql"), headers={"accept": "text/html"})
        self.assertContains(response, "GraphiQL")


class ProductionSettingsTests(SimpleTestCase):
    """DEBUG decides whether the site runs with production or development settings."""

    def _settings(self, debug):
        with patch.dict(os.environ, {"DEBUG": debug}):
            return runpy.run_path(project_settings.__file__)

    def test_production_compresses_and_caches_static_files(self):
        backend = self._settings("False")["STORAGES"]["staticfiles"]["BACKEND"]
        self.assertEqual(backend, "whitenoise.storage.CompressedManifestStaticFilesStorage")

    def test_production_only_sends_cookies_over_https(self):
        production = self._settings("False")
        self.assertTrue(production["SESSION_COOKIE_SECURE"])
        self.assertTrue(production["CSRF_COOKIE_SECURE"])

    def test_development_works_without_https_or_collectstatic(self):
        development = self._settings("True")
        self.assertFalse(development["SESSION_COOKIE_SECURE"])
        self.assertFalse(development["CSRF_COOKIE_SECURE"])
        self.assertEqual(
            development["STORAGES"]["staticfiles"]["BACKEND"],
            "django.contrib.staticfiles.storage.StaticFilesStorage",
        )


class DatabaseSettingsTests(SimpleTestCase):
    """DATABASE_PATH lets a container keep the database on a volume."""

    def _database_name(self, path):
        with patch.dict(os.environ, {"DATABASE_PATH": path}):
            return str(runpy.run_path(project_settings.__file__)["DATABASES"]["default"]["NAME"])

    def test_database_path_moves_the_database(self):
        self.assertEqual(self._database_name("/data/db.sqlite3"), "/data/db.sqlite3")

    def test_database_is_in_the_project_folder_by_default(self):
        self.assertEqual(self._database_name(""), str(settings.BASE_DIR / "db.sqlite3"))


class PuzzleGenerationServiceTests(TestCase):
    def _mock_puzzles(self):
        return [{
            'title': 'Binary Search Gate',
            'description': 'Find the missing midpoint token.',
            'puzzle_question': 'What is the midpoint index for 0..8?',
            'puzzle_answer': '4',
            'alternate_answers': 'four',
            'hint': 'Use integer division.',
        }]

    @patch('escape.services.puzzle_generation.get_provider')
    def test_generate_and_store_auto_approves_to_room(self, mock_get_provider):
        class FakeProvider:
            def generate_puzzles(self, topic=None, count=5, custom_prompt=None):
                return self._puzzles

        fake_provider = FakeProvider()
        fake_provider._puzzles = self._mock_puzzles()
        mock_get_provider.return_value = fake_provider

        result = generate_and_store_puzzles(
            topic='algorithms',
            count=1,
            auto_approve=True,
        )

        self.assertEqual(result['created_count'], 1)
        self.assertEqual(result['approved_count'], 1)
        self.assertEqual(result['duplicate_skipped_count'], 0)
        self.assertEqual(Room.objects.count(), 1)
        self.assertEqual(GeneratedPuzzle.objects.count(), 1)
        self.assertEqual(
            GeneratedPuzzle.objects.first().status,
            GeneratedPuzzle.STATUS_APPROVED,
        )

    @patch('escape.services.puzzle_generation.get_provider')
    def test_generate_and_store_skips_invalid_payload(self, mock_get_provider):
        class FakeProvider:
            def generate_puzzles(self, topic=None, count=5, custom_prompt=None):
                return [{'title': 'Missing required keys'}]

        mock_get_provider.return_value = FakeProvider()
        result = generate_and_store_puzzles(count=1)

        self.assertEqual(result['created_count'], 0)
        self.assertEqual(result['skipped_count'], 1)
        self.assertEqual(result['duplicate_skipped_count'], 0)
        self.assertEqual(GeneratedPuzzle.objects.count(), 0)

    @patch('escape.services.puzzle_generation.get_provider')
    def test_generate_and_store_prevents_duplicate_room_on_auto_approve(self, mock_get_provider):
        class FakeProvider:
            def generate_puzzles(self, topic=None, count=5, custom_prompt=None):
                return [{
                    'title': 'Binary Search Gate',
                    'description': 'Find the missing midpoint token.',
                    'puzzle_question': 'What is the midpoint index for 0..8?',
                    'puzzle_answer': '4',
                    'alternate_answers': 'four',
                    'hint': 'Use integer division.',
                }]

        Room.objects.create(
            order=1,
            title='Binary Search Gate',
            description='Existing room',
            puzzle_question='What is the midpoint index for 0..8?',
            puzzle_answer='4',
        )
        mock_get_provider.return_value = FakeProvider()

        result = generate_and_store_puzzles(count=1, auto_approve=True)

        self.assertEqual(result['created_count'], 0)
        self.assertEqual(result['approved_count'], 0)
        self.assertEqual(result['skipped_count'], 1)
        self.assertEqual(result['duplicate_skipped_count'], 1)
        self.assertIn('duplicate live room exists', result['errors'][0])
        self.assertEqual(Room.objects.count(), 1)
        self.assertEqual(GeneratedPuzzle.objects.count(), 0)


class AdminGeneratePuzzlesViewTests(TestCase):
    def test_admin_generate_redirects_without_session(self):
        response = self.client.get(reverse('admin_generate_puzzles'))
        self.assertRedirects(response, reverse('admin_terminal'), fetch_redirect_response=False)

    def test_admin_generate_page_loads_with_admin_session(self):
        session = self.client.session
        session['is_admin'] = True
        session.save()

        response = self.client.get(reverse('admin_generate_puzzles'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Generate AI Puzzles')

    @patch('escape.views.generate_and_store_puzzles')
    def test_admin_generate_posts_with_auto_approve(self, mock_generate):
        session = self.client.session
        session['is_admin'] = True
        session.save()

        mock_generate.return_value = {
            'provider_type': 'OpenAI',
            'generated_count': 1,
            'created_count': 1,
            'approved_count': 1,
            'skipped_count': 0,
            'duplicate_skipped_count': 0,
            'errors': [],
        }

        response = self.client.post(reverse('admin_generate_puzzles'), {
            'topic': 'css',
            'count': '1',
            'provider': 'openai',
            'prompt': '',
            'confirm_live_publish': 'on',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'auto-approved 1 puzzle')
        self.assertContains(response, '[[ GENERATION SUMMARY ]]')
        self.assertContains(response, 'Completed with no issues.')
        self.assertContains(response, 'Review Generated Puzzles')
        mock_generate.assert_called_once()
        self.assertTrue(mock_generate.call_args.kwargs['auto_approve'])

    @patch('escape.views.generate_and_store_puzzles')
    def test_admin_generate_shows_duplicate_prevention_banner(self, mock_generate):
        session = self.client.session
        session['is_admin'] = True
        session.save()

        mock_generate.return_value = {
            'provider_type': 'OpenAI',
            'generated_count': 2,
            'created_count': 1,
            'approved_count': 1,
            'skipped_count': 1,
            'duplicate_skipped_count': 1,
            'errors': ['Puzzle #2: duplicate live room exists for this title/question'],
        }

        response = self.client.post(reverse('admin_generate_puzzles'), {
            'topic': 'css',
            'count': '2',
            'provider': 'openai',
            'prompt': '',
            'confirm_live_publish': 'on',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Prevented 1 duplicate live publish.')
        self.assertContains(response, 'Completed with warnings. Review details below.')
        self.assertContains(response, 'Show Details')
        self.assertContains(response, 'duplicate live room exists for this title/question')

    @patch('escape.views.generate_and_store_puzzles')
    def test_admin_generate_requires_publish_confirmation(self, mock_generate):
        session = self.client.session
        session['is_admin'] = True
        session.save()

        response = self.client.post(reverse('admin_generate_puzzles'), {
            'topic': 'css',
            'count': '1',
            'provider': 'openai',
            'prompt': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Confirm live publish before generating auto-approved puzzles.')
        mock_generate.assert_not_called()


class GeneratePuzzlesCommandTests(TestCase):
    @patch('escape.management.commands.generate_puzzles.generate_and_store_puzzles')
    def test_command_uses_shared_service(self, mock_generate):
        mock_generate.return_value = {
            'provider_type': 'Anthropic',
            'generated_count': 1,
            'created_count': 1,
            'approved_count': 0,
            'skipped_count': 0,
            'errors': [],
        }

        out = StringIO()
        call_command('generate_puzzles', topic='http', count=1, stdout=out)

        self.assertIn('Successfully generated 1 puzzle', out.getvalue())
        mock_generate.assert_called_once()
        self.assertFalse(mock_generate.call_args.kwargs['auto_approve'])


class AdminPasswordTests(TestCase):
    """Admin login must be off until ADMIN_PASSWORD is set, then accept only that value."""

    def setUp(self):
        self.room = Room.objects.create(
            order=1,
            title="Test Room",
            description="A test room",
            puzzle_question="What is 1+1?",
            puzzle_answer="2",
        )

    def _start_game(self):
        session = self.client.session
        session["current_room_id"] = self.room.id
        session.save()

    @skipIf(os.environ.get("ADMIN_PASSWORD"), "ADMIN_PASSWORD is set in this environment")
    def test_there_is_no_built_in_password(self):
        self.assertEqual(settings.ADMIN_PASSWORD, "")

    @override_settings(ADMIN_PASSWORD="")
    def test_login_page_refuses_everything_when_no_password_is_set(self):
        for code in ("", "admin123"):
            self.client.post(reverse("admin_terminal"), {"admin_code": code})
            self.assertFalse(self.client.session.get("is_admin"), code)

    @override_settings(ADMIN_PASSWORD="")
    def test_game_prompt_refuses_everything_when_no_password_is_set(self):
        self._start_game()
        for answer in ("sudo login", "sudo login admin123"):
            response = self.client.post(reverse("room"), {"answer": answer})
            self.assertContains(response, "ACCESS DENIED")
            self.assertFalse(self.client.session.get("is_admin"), answer)

    @override_settings(ADMIN_PASSWORD="escape42")
    def test_configured_password_works_on_login_page(self):
        response = self.client.post(reverse("admin_terminal"), {"admin_code": "escape42"})
        self.assertRedirects(response, reverse("admin_terminal"))
        self.assertTrue(self.client.session.get("is_admin"))

    @override_settings(ADMIN_PASSWORD="escape42")
    def test_configured_password_works_in_game_prompt(self):
        self._start_game()
        response = self.client.post(reverse("room"), {"answer": "sudo login escape42"})
        self.assertRedirects(response, reverse("admin_terminal"))
        self.assertTrue(self.client.session.get("is_admin"))

    @override_settings(ADMIN_PASSWORD="escape42")
    def test_wrong_password_is_refused(self):
        self.client.post(reverse("admin_terminal"), {"admin_code": "admin123"})
        self.assertFalse(self.client.session.get("is_admin"))
