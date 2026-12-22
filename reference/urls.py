from django.urls import path

from . import views
from .views import ReferenceView

app_name = "reference"

urlpatterns = [
    path("search/", views.search, name="search"),
    path("", ReferenceView.as_view(), name="index"),
    path("books/<slug:slug>/", views.book_download, name="book"),
    path("<path:path>/", ReferenceView.as_view(), name="view"),
]
