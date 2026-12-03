from django.core.management.base import BaseCommand

from donations import cleanup


class Command(BaseCommand):
    help = ("Закрывает попытки пожертвования, брошенные на странице FreedomPay: "
            "сначала уточняет статус у FreedomPay, оплаченные помечает оплаченными.")

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=cleanup.BATCH,
                            help="Сколько попыток проверить за один запуск (по умолчанию %(default)s).")

    def handle(self, *args, limit, **options):
        self.stdout.write(str(cleanup.close_stale(limit=limit)))
