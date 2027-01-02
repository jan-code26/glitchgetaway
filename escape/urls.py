from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from strawberry.django.views import GraphQLView

from . import views
from .schema import schema

urlpatterns = [
    path('', views.portfolio, name='portfolio'),  # Portfolio homepage
    path('guide/', views.guide, name='guide'),  # How to play and how it was built
    path('play/', views.home, name='home'),  # Game entry point - redirects to play/room/
    path('play/room/', views.room_view, name='room'),  # Active game room
    path('play/success/', views.success_view, name='success'),  # Game completion
    path('play/leaderboard/', views.leaderboard_view, name='leaderboard'),  # Leaderboard
    path('play/register/', views.register_view, name='register'),  # Registration
    path('play/login/', views.login_view, name='login'),  # Login
    path('play/logout/', views.logout_view, name='logout'),  # Logout
    path('play/admin-terminal/', views.admin_terminal, name='admin_terminal'),
    path('play/admin-add-room/', views.admin_add_room, name='admin_add_room'),
    path('play/admin-upload-rooms/', views.admin_upload_rooms, name='admin_upload_rooms'),
    path('play/admin-generate-puzzles/', views.admin_generate_puzzles, name='admin_generate_puzzles'),
    # The API only reads data, so other clients may post queries without a CSRF token.
    # Remove csrf_exempt before adding any mutations.
    path('graphql/', csrf_exempt(GraphQLView.as_view(schema=schema)), name='graphql'),
    path('healthz/', views.health_check, name='health_check'),  # Health check endpoint
]
