from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("requests/", views.all_requests, name="all_requests"),
    path("requests/new/", views.request_new, name="request_new"),
    path("requests/<int:pk>/", views.request_detail, name="request_detail"),
    path("requests/<int:pk>/edit/", views.request_edit, name="request_edit"),
    path("requests/<int:pk>/amend/", views.request_amend, name="request_amend"),
    path("requests/<int:pk>/delete/", views.request_delete, name="request_delete"),
    path("requests/<int:pk>/upload/", views.request_upload, name="request_upload"),
    path("requests/<int:pk>/<str:action>/", views.request_action, name="request_action"),
    path("approvals/", views.approvals, name="approvals"),
    path("purchasing/", views.purchasing_queue, name="purchasing_queue"),
    path("spending/", views.spending, name="spending"),
    path("suppliers/", views.suppliers, name="suppliers"),
    path("suppliers/<int:pk>/edit/", views.supplier_edit, name="supplier_edit"),
    path("attachments/<int:pk>/", views.attachment, name="attachment"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register_user, name="register"),
]
