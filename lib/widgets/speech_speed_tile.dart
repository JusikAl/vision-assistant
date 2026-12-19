import 'package:flutter/material.dart';

import '../services/app_settings.dart';

/// Choice of the speech speed. The list takes the full width, so it also
/// fits with a large system font.
class SpeechSpeedTile extends StatelessWidget {
  const SpeechSpeedTile({
    super.key,
    required this.value,
    required this.onChanged,
  });

  final SpeechSpeed value;
  final ValueChanged<SpeechSpeed> onChanged;

  @override
  Widget build(BuildContext context) => MergeSemantics(
    child: ListTile(
      contentPadding: EdgeInsets.zero,
      leading: const Icon(Icons.speed),
      title: const Text('Скорость речи'),
      subtitle: DropdownButton<SpeechSpeed>(
        isExpanded: true,
        value: value,
        onChanged: (speed) {
          if (speed != null && speed != value) onChanged(speed);
        },
        items: [
          for (final speed in SpeechSpeed.values)
            DropdownMenuItem(value: speed, child: Text(speed.label)),
        ],
      ),
    ),
  );
}
