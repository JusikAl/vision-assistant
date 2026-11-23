def is_admin(user):
    return user.is_authenticated and user.is_active and user.is_staff and (
        user.is_superuser or user.groups.filter(name="Admin").exists())


def owned(queryset, user, field="user"):
    return queryset if is_admin(user) else queryset.filter(**{field: user})
