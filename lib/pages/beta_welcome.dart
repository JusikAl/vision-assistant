import 'package:flutter/material.dart';

import '../services/beta_diagnostics.dart';

class BetaWelcomeGate extends StatefulWidget {
  const BetaWelcomeGate({super.key, required this.child, this.platform});
  final Widget child;
  final BetaPlatform? platform;
  @override
  State<BetaWelcomeGate> createState() => _BetaWelcomeGateState();
}

class _BetaWelcomeGateState extends State<BetaWelcomeGate> {
  late final platform = widget.platform ?? BetaPlatform();
  bool accepted = false, loading = true, saving = false;
  @override
  void initState() {
    super.initState();
    platform
        .metadata()
        .then((data) {
          if (mounted) {
            setState(() {
              accepted = data['welcome_accepted'] == true;
              loading = false;
            });
          }
        })
        .catchError((Object _) {
          if (mounted) setState(() => loading = false);
        });
  }

  @override
  Widget build(BuildContext context) {
    if (accepted) return widget.child;
    if (loading) {
      return const Scaffold(
        body: Center(
          child: CircularProgressIndicator(
            semanticsLabel: 'Подготовка тестовой версии',
          ),
        ),
      );
    }
    return BetaWelcomePage(
      onAccept: saving
          ? null
          : () async {
              setState(() => saving = true);
              try {
                await platform.acceptWelcome();
              } catch (_) {
                /* consent still applies this session */
              }
              if (mounted) setState(() => accepted = true);
            },
    );
  }
}

class BetaWelcomePage extends StatelessWidget {
  const BetaWelcomePage({super.key, this.onAccept});
  final VoidCallback? onAccept;
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Тестовая версия')),
    body: SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Semantics(
              header: true,
              child: Text(
                'AI Navigation Assistant — тестовая версия',
                style: Theme.of(context).textTheme.headlineSmall,
              ),
            ),
            const SizedBox(height: 20),
            const Text(
              'Это экспериментальный прототип. Возможны ошибки обнаружения препятствий и задержки предупреждений.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Приложение нельзя использовать как единственное средство навигации. Тестирование движения проводите только в безопасной контролируемой среде с сопровождающим.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Камера и микрофон используются для обнаружения объектов и голосовых команд. Они включаются после начала тестирования и выдачи разрешений.',
            ),
            const SizedBox(height: 12),
            Semantics(
              header: true,
              child: Text(
                'Куда уходят снимки и координаты',
                style: Theme.of(context).textTheme.titleMedium,
              ),
            ),
            const SizedBox(height: 8),
            const Text(
              'Обнаружение препятствий и чтение текста («прочитай», «какой автобус») всегда работают на самом телефоне, без интернета: эти снимки никуда не отправляются.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Если вы введёте ключ устройства в «Облачных функциях», то по команде «опиши окружение» снимок с камеры отправляется на сайт проекта и в Anthropic (модель Claude) для описания.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Для поиска ближайших мест и пешеходного маршрута ваши координаты отправляются в 2ГИС: напрямую, если вы введёте ключ 2ГИС, или через сайт проекта.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Сервер в локальной сети получает снимки только после ввода кода сопряжения, связь с ним шифруется.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Для голосовой команды скажите «Эй, Нави», затем «начать», «закончить», «что впереди», «прочитай» или «какой автобус». Произносить команду можно сразу после ключевой фразы.',
            ),
            const SizedBox(height: 12),
            const Text(
              'Диагностика не включает записи микрофона, изображения, свободную речь или координаты. Отчёт передаётся только по вашему действию через меню «Поделиться».',
            ),
            const SizedBox(height: 24),
            FilledButton(
              onPressed: onAccept,
              child: const Text('Начать тестирование'),
            ),
          ],
        ),
      ),
    ),
  );
}
