import 'navigation/navigation_assistant.dart';
import 'navigation/place_category.dart';
import 'voice_command_parser.dart';

/// Replaceable with a fresh-frame VLM router later; STT never depends on VLM.
abstract interface class SceneDescriptionSource {
  Future<String> describe();
}

class LocalSceneDescription implements SceneDescriptionSource {
  LocalSceneDescription(this.snapshot);
  final String Function() snapshot;
  @override
  Future<String> describe() async => snapshot();
}

class VoiceCommandHandler {
  VoiceCommandHandler({
    required this.start,
    required this.stop,
    required this.scene,
    required this.previousMessage,
    required this.setWarnings,
    this.navigation,
    this.measureDistance,
  });
  final Future<bool> Function() start;
  final Future<void> Function() stop;
  final SceneDescriptionSource scene;
  final String Function() previousMessage;
  final void Function(bool) setWarnings;
  final NavigationActions? navigation;

  /// Spoken distance to the object in front (geometry, approximate).
  final Future<String> Function()? measureDistance;
  bool _busy = false;

  Future<String> handle(String transcript) {
    final command = VoiceCommandParser.parse(transcript);
    final free =
        const {
          VoiceCommand.unknown,
          VoiceCommand.findPlace,
          VoiceCommand.startRoute,
        }.contains(command)
        ? VoiceCommandParser.spokenPlace(transcript)
        : null;
    return free != null
        ? handleCommand(VoiceCommand.findPlace, place: free)
        : handleCommand(command, place: VoiceCommandParser.place(transcript));
  }

  Future<String> handleCommand(
    VoiceCommand command, {
    PlaceQuery? place,
  }) async {
    if (_busy) return 'Предыдущая команда ещё выполняется';
    _busy = true;
    try {
      switch (command) {
        case VoiceCommand.start:
          return await start()
              ? 'Обнаружение запущено'
              : 'Не удалось запустить обнаружение';
        case VoiceCommand.stop:
          await stop();
          // "Стоп" stops everything that talks to the user, the route too.
          final nav = navigation;
          return nav != null && nav.guiding
              ? '${await nav.stopRoute()} Обнаружение остановлено'
              : 'Обнаружение остановлено';
        case VoiceCommand.describe:
          try {
            return await scene.describe().timeout(const Duration(seconds: 3));
          } catch (_) {
            return 'Актуальное описание недоступно';
          }
        case VoiceCommand.describeEnvironment:
          // The router exposes the VLM intent; no VLM service exists yet.
          return 'Описание окружения пока недоступно';
        case VoiceCommand.repeat:
          final previous = previousMessage();
          return previous.isEmpty
              ? 'Пока нечего повторять'
              : 'Повтор предыдущего сообщения: $previous';
        case VoiceCommand.enableWarnings:
          setWarnings(true);
          return 'Автоматические предупреждения включены';
        case VoiceCommand.disableWarnings:
          setWarnings(false);
          return 'Автоматические предупреждения выключены';
        case VoiceCommand.help:
          return 'Скажите «Эй, Нави», затем команду: начать, остановить, что впереди, повтори, '
              'найди и название места, например найди кафе, отмени маршрут, '
              'сколько до препятствия, прочитай или какой автобус';
        case VoiceCommand.findPlace:
          final nav = navigation;
          if (nav == null || place == null) return 'Навигация недоступна';
          return await nav.findNearest(place);
        case VoiceCommand.startRoute:
          return await navigation?.startRoute() ?? 'Навигация недоступна';
        case VoiceCommand.stopRoute:
          return await navigation?.stopRoute() ?? 'Навигация недоступна';
        case VoiceCommand.measureDistance:
          return await measureDistance?.call() ??
              'Оценка расстояния недоступна';
        case VoiceCommand.readText:
        case VoiceCommand.whichBus:
          // Executed by the controller (TextReader).
          return 'Чтение текста недоступно';
        case VoiceCommand.unknown:
          return 'Команда не распознана';
      }
    } finally {
      _busy = false;
    }
  }
}
