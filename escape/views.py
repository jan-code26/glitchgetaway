from django.shortcuts import render, redirect

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import DurationField, ExpressionWrapper, F
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.utils.crypto import constant_time_compare
import json

from .models import GameSession, Room
from .services.puzzle_generation import (
    build_generation_context,
    generate_and_store_puzzles,
)

LEADERBOARD_CACHE_KEY = 'leaderboard:top10'
LEADERBOARD_CACHE_SECONDS = 30


def _is_admin_password(value):
    """True only if an admin password is configured and value matches it."""
    return bool(settings.ADMIN_PASSWORD) and constant_time_compare(value, settings.ADMIN_PASSWORD)


def _leaderboard_qs():
    """Completed GameSessions annotated with elapsed duration, ordered fastest first."""
    return (
        GameSession.objects
        .filter(completed=True)
        .annotate(elapsed=ExpressionWrapper(
            F('finished_at') - F('started_at'),
            output_field=DurationField(),
        ))
        .order_by('elapsed', 'total_attempts')
    )


def _top_runs():
    """The ten best runs as plain dicts, from the cache if they are there (cache-aside)."""
    top_runs = cache.get(LEADERBOARD_CACHE_KEY)
    if top_runs is None:  # an empty leaderboard is cached too
        top_runs = [
            {
                'display_name': run.display_name,
                'elapsed_display': run.elapsed_display,
                'total_attempts': run.total_attempts,
            }
            for run in _leaderboard_qs()[:10]
        ]
        cache.set(LEADERBOARD_CACHE_KEY, top_runs, LEADERBOARD_CACHE_SECONDS)
    return top_runs


def get_progress(request):
    room_id = request.session.get('current_room_id')
    total = Room.objects.count()
    current_room = Room.objects.filter(id=room_id).first()
    solved = current_room.rooms_before().count() if current_room else 0
    bar = '█' * solved + '-' * (total - solved)
    return {'solved': solved, 'total': total, 'bar': bar}


def portfolio(request):
    """Serve the portfolio landing page"""
    return render(request, 'escape/portfolio.html')


def guide(request):
    """How to play, how the project was built, and what's planned."""
    return render(request, 'escape/guide.html')


def _start_game(request):
    """Put the player in the first room and start the clock. Returns None if there are no rooms."""
    first_room = Room.objects.first()
    if not first_room:
        return None
    user = request.user if request.user.is_authenticated else None
    game_session = GameSession.objects.create(
        user=user,
        display_name=user.username if user else 'Anonymous',
    )
    request.session['current_room_id'] = first_room.id
    request.session['attempts'] = {}
    request.session['game_session_id'] = game_session.id
    return first_room


def _finished_game(request):
    """The game this player finished last, or None if they're still playing."""
    return GameSession.objects.filter(
        id=request.session.get('game_session_id'),
        completed=True,
    ).first()


def _no_rooms_response():
    return HttpResponse("No rooms available. Please contact administrator.", status=500)


def home(request):
    """Redirect to the game; creates a GameSession when a fresh game starts."""
    if 'current_room_id' not in request.session and _start_game(request) is None:
        return _no_rooms_response()
    return redirect('room')


def health_check(request):
    return JsonResponse({"status": "ok"})


def room_view(request):
    room = Room.objects.filter(id=request.session.get('current_room_id')).first()
    if not room:
        if request.method == 'POST' and _finished_game(request):
            return redirect('success')  # Enter was pressed twice on the last answer
        # No game yet, a deleted room, or a visitor without cookies, such as a link preview.
        # Start the game here: a redirect to home would send visitors without cookies in circles.
        room = _start_game(request)
        if room is None:
            return _no_rooms_response()
        if request.method == 'POST':
            return redirect('room')

    game_session = GameSession.objects.filter(id=request.session.get('game_session_id')).first()
    start_iso = game_session.started_at.isoformat() if game_session else ''

    def render_room(error=None):
        return render(request, 'escape/room.html', {
            'room': room,
            'error': error,
            'progress': get_progress(request),
            'game_session': game_session,
            'game_session_start_iso': start_iso,
        })

    if request.method == 'POST':
        answer = request.POST.get('answer', '').strip().lower()

        if answer.startswith("sudo login"):
            code = answer.split()[-1]
            if _is_admin_password(code):
                request.session['is_admin'] = True
                return redirect('admin_terminal')
            else:
                return render_room("[[ ACCESS DENIED ]] Invalid admin code.")

        room_id = room.id
        attempts = request.session.get('attempts', {})
        room_attempts = attempts.get(str(room_id), 0)

        if answer == 'hint':
            if room_attempts >= 3:
                return render_room(f"[[ SYSTEM HINT ]] {room.hint}")
            else:
                return render_room("[[ SYSTEM MESSAGE ]] Hint not available yet. Try solving first.")

        elif answer == 'help':
            return render_room("[[ COMMANDS ]] help, hint, clear, leaderboard")

        elif answer == 'clear':
            return render_room("")

        elif answer == 'leaderboard':
            return redirect('leaderboard')

        if room.is_answer_correct(answer):
            attempts.pop(str(room_id), None)
            request.session['attempts'] = attempts
            next_room = room.next_room()
            if next_room:
                request.session['current_room_id'] = next_room.id
                return redirect('room')
            if game_session and not game_session.completed:
                game_session.completed = True
                game_session.finished_at = timezone.now()
                game_session.save(update_fields=['completed', 'finished_at'])
                cache.delete(LEADERBOARD_CACHE_KEY)
            # The next visit to the game starts a new run. The player stays logged in.
            request.session.pop('current_room_id', None)
            return redirect('success')
        else:
            attempts[str(room_id)] = room_attempts + 1
            request.session['attempts'] = attempts
            if game_session:
                game_session.total_attempts += 1
                game_session.save(update_fields=['total_attempts'])
            return render_room("[[ SYSTEM ]] Incorrect. Try again.")

    return render_room()


def success_view(request):
    """Show the result of a finished game. Anyone who hasn't finished goes back to the game."""
    game_session = _finished_game(request)
    if not game_session:
        return redirect('home')
    elapsed = game_session.finished_at - game_session.started_at
    rank = _leaderboard_qs().filter(elapsed__lt=elapsed).count() + 1
    return render(request, 'escape/success.html', {'game_session': game_session, 'rank': rank})


def leaderboard_view(request):
    return render(request, 'escape/leaderboard.html', {'top_runs': _top_runs()})


# ── Auth views ────────────────────────────────────────────────────────────────

def register_view(request):
    if request.user.is_authenticated:
        return redirect('home')
    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()
        if not username or not password:
            error = "[[ ERROR ]] Username and password are required."
        elif User.objects.filter(username=username).exists():
            error = "[[ ERROR ]] Username already taken. Choose another."
        else:
            try:
                validate_password(password, user=User(username=username))
            except ValidationError as exc:
                error = f"[[ ERROR ]] {' '.join(exc.messages)}"
            else:
                user = User.objects.create_user(username=username, password=password)
                login(request, user)
                return redirect('home')
    return render(request, 'escape/register.html', {'error': error})


def login_view(request):
    if request.user.is_authenticated:
        return redirect('home')
    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect('home')
        else:
            error = "[[ ERROR ]] Invalid credentials. Try again."
    return render(request, 'escape/login.html', {'error': error})


def logout_view(request):
    logout(request)
    return redirect('portfolio')


# ── Admin views ───────────────────────────────────────────────────────────────

def admin_terminal(request):
    if not request.session.get('is_admin'):
        if request.method == 'POST' and _is_admin_password(request.POST.get('admin_code', '')):
            request.session['is_admin'] = True
            return redirect('admin_terminal')
        else:
            return render(request, 'escape/admin_login.html')

    output = ""
    if request.method == 'POST' and 'command' in request.POST:
        cmd = request.POST['command'].strip().lower()

        if cmd.startswith('add_room'):
            return redirect('admin_add_room')

        elif cmd == 'list_rooms':
            output = "\n".join([f"{r.id}. {r.title}" for r in Room.objects.all()])

        elif cmd.startswith('delete_room'):
            try:
                pk = int(cmd.split()[-1])
                Room.objects.filter(pk=pk).delete()
                output = f"Room {pk} deleted."
            except Exception:
                output = "Invalid room ID."

        elif cmd == 'upload_rooms':
            return redirect('admin_upload_rooms')

        elif cmd == 'generate_puzzles':
            return redirect('admin_generate_puzzles')

        elif cmd == 'logout':
            request.session['is_admin'] = False
            return redirect('home')

        else:
            output = (
                "Unknown command. Try: list_rooms, add_room, delete_room <id>, "
                "upload_rooms, generate_puzzles, logout"
            )

    return render(request, 'escape/admin_terminal.html', {'output': output})


def admin_add_room(request):
    if not request.session.get('is_admin'):
        return redirect('admin_terminal')

    if request.method == 'POST':
        Room.objects.create(
            order=int(request.POST.get('order') or Room.next_order()),
            title=request.POST['title'],
            description=request.POST['description'],
            puzzle_question=request.POST['question'],
            puzzle_answer=request.POST['answer'],
            alternate_answers=request.POST.get('alternate_answers', ''),
            hint=request.POST['hint']
        )
        return redirect('admin_terminal')

    return render(request, 'escape/admin_add_room.html', {'next_order': Room.next_order()})


def admin_upload_rooms(request):
    if not request.session.get('is_admin'):
        return redirect('admin_terminal')

    if request.method == 'POST':
        raw_json = request.POST.get('room_data', '')
        try:
            data = json.loads(raw_json)
            next_order = Room.next_order()
            new_rooms = [
                Room(
                    order=item.get('order', next_order + position),
                    title=item['title'],
                    description=item['description'],
                    puzzle_question=item['puzzle_question'],
                    puzzle_answer=item['puzzle_answer'],
                    alternate_answers=item.get('alternate_answers', ''),
                    hint=item.get('hint', '')
                ) for position, item in enumerate(data)
            ]
            Room.objects.bulk_create(new_rooms)
            messages.success(request, f"Uploaded {len(new_rooms)} rooms successfully.")
            return redirect('admin_terminal')
        except Exception as e:
            messages.error(request, f"Upload failed: {e}")

    return render(request, 'escape/admin_upload_rooms.html')


def admin_generate_puzzles(request):
    if not request.session.get('is_admin'):
        return redirect('admin_terminal')

    output_lines = []
    duplicate_skipped_count = 0
    generation_summary = None
    generation_errors = []
    provider_choices = ['anthropic', 'openai', 'gemini']
    form_values = {
        'topic': '',
        'count': '5',
        'provider': '',
        'prompt': '',
        'confirm_live_publish': False,
    }

    if request.method == 'POST':
        topic = request.POST.get('topic', '').strip() or None
        custom_prompt = request.POST.get('prompt', '').strip() or None
        provider_name = request.POST.get('provider', '').strip().lower() or None
        count_value = request.POST.get('count', '5').strip()
        confirm_live_publish = request.POST.get('confirm_live_publish') == 'on'

        form_values.update({
            'topic': topic or '',
            'count': count_value,
            'provider': provider_name or '',
            'prompt': custom_prompt or '',
            'confirm_live_publish': confirm_live_publish,
        })

        try:
            count = int(count_value)
        except ValueError:
            count = -1

        if provider_name and provider_name not in provider_choices:
            output_lines.append('[[ ERROR ]] Invalid provider selection.')
        elif not confirm_live_publish:
            output_lines.append(
                '[[ ERROR ]] Confirm live publish before generating auto-approved puzzles.'
            )
        elif count < 1 or count > 20:
            output_lines.append('[[ ERROR ]] Count must be between 1 and 20.')
        else:
            context, _ = build_generation_context(
                topic=topic,
                count=count,
                custom_prompt=custom_prompt,
            )
            output_lines.append(f'[[ INFO ]] Generating puzzles with {context}...')
            output_lines.append('[[ INFO ]] Auto-approval is enabled for UI generation.')

            try:
                result = generate_and_store_puzzles(
                    topic=topic,
                    count=count,
                    custom_prompt=custom_prompt,
                    provider_name=provider_name,
                    auto_approve=True,
                    approved_by=request.user if request.user.is_authenticated else None,
                )
                output_lines.append(f"[[ SUCCESS ]] Provider: {result['provider_type']}")
                output_lines.append(
                    (
                        '[[ SUCCESS ]] Created '
                        f"{result['created_count']} and auto-approved {result['approved_count']} puzzle"
                        f"{'s' if result['approved_count'] != 1 else ''}."
                    )
                )
                duplicate_skipped_count = result.get('duplicate_skipped_count', 0)
                if duplicate_skipped_count:
                    output_lines.append(
                        f"[[ INFO ]] Prevented {duplicate_skipped_count} duplicate live publish"
                        f"{'es' if duplicate_skipped_count != 1 else ''}."
                    )
                if result['skipped_count']:
                    output_lines.append(
                        f"[[ WARNING ]] Skipped {result['skipped_count']} invalid puzzle"
                        f"{'s' if result['skipped_count'] != 1 else ''}."
                    )
                    for err in result['errors']:
                        output_lines.append(f' - {err}')

                generation_summary = {
                    'provider_type': result.get('provider_type', 'Unknown'),
                    'generated_count': result.get('generated_count', 0),
                    'approved_count': result.get('approved_count', 0),
                    'duplicate_skipped_count': duplicate_skipped_count,
                    'skipped_count': result.get('skipped_count', 0),
                }
                generation_errors = result.get('errors', [])
            except (ValueError, ImportError) as exc:
                output_lines.append(f'[[ ERROR ]] {exc}')
            except Exception as exc:
                output_lines.append(f'[[ ERROR ]] Failed to generate puzzles: {exc}')

    return render(
        request,
        'escape/admin_generate_puzzles.html',
        {
            'output': '\n'.join(output_lines),
            'duplicate_skipped_count': duplicate_skipped_count,
            'generation_summary': generation_summary,
            'generation_errors': generation_errors,
            'provider_choices': provider_choices,
            'form_values': form_values,
        },
    )

