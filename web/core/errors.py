from django.shortcuts import render


def page(request, code, title, message):
    return render(request, "core/error.html", {"code": code, "title": title, "message": message}, status=code)


def bad_request(request, exception=None):
    return page(request, 400, "Не удалось обработать запрос", "Проверьте адрес и данные формы. Можно вернуться на главную и попробовать снова.")


def forbidden(request, exception=None):
    return page(request, 403, "Нет доступа к этой странице", "Войдите в нужный аккаунт. Для некоторых разделов нужны права тестировщика или разработчика.")


def not_found(request, exception=None):
    return page(request, 404, "Страница не найдена", "Возможно, адрес изменился или запись больше недоступна. Найдите нужный раздел через меню.")


def server_error(request):
    return page(request, 500, "Сервис временно недоступен", "Попробуйте ещё раз позже. Если ошибка повторяется, сообщите команде NaviSense.")
