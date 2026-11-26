def visible_sessions(user):
    from .models import TestSession
    qs = TestSession.objects.all()
    return qs if user.has_perm("reports.view_all_reports") else qs.filter(owner=user)
