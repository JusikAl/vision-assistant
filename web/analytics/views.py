from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from .queries import analytics_data


@login_required
def index(request):
    return render(request, "analytics/index.html", analytics_data(request.user))
