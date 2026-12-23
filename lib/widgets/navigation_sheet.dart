import 'package:flutter/material.dart';

import '../services/navigation/place_category.dart';

/// What the user picked in [NavigationSheet]: a place to find, or null for
/// "continue to the last place".
typedef NavigationChoice = ({PlaceQuery? place});

/// Where to go, by buttons: the same search and guidance as by voice. Pops a
/// [NavigationChoice], or null when closed.
class NavigationSheet extends StatefulWidget {
  const NavigationSheet({super.key, this.lastPlace});

  /// Name of the last place found, or null when there is none.
  final String? lastPlace;

  static Future<NavigationChoice?> show(
    BuildContext context, {
    String? lastPlace,
  }) => showModalBottomSheet<NavigationChoice>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (_) => NavigationSheet(lastPlace: lastPlace),
  );

  @override
  State<NavigationSheet> createState() => _NavigationSheetState();
}

class _NavigationSheetState extends State<NavigationSheet> {
  static const _places = [
    (PlaceCategory.pharmacy, 'Аптека', Icons.local_pharmacy),
    (PlaceCategory.busStop, 'Остановка', Icons.directions_bus),
    (PlaceCategory.store, 'Магазин', Icons.store),
    (PlaceCategory.magnum, 'Магнум', Icons.shopping_cart),
  ];
  final _other = TextEditingController();

  @override
  void dispose() {
    _other.dispose();
    super.dispose();
  }

  void _pick(PlaceQuery? place) =>
      Navigator.of(context).pop<NavigationChoice>((place: place));

  void _findOther() {
    final text = _other.text.trim();
    if (text.isNotEmpty) _pick(SpokenPlace(text));
  }

  @override
  Widget build(BuildContext context) {
    final last = widget.lastPlace;
    const big = Size.fromHeight(56);
    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        16,
        16,
        16,
        16 + MediaQuery.viewInsetsOf(context).bottom, // the keyboard
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        spacing: 8,
        children: [
          Semantics(
            header: true,
            child: Text(
              'Найти ближайшее и вести',
              style: Theme.of(context).textTheme.titleLarge,
              textAlign: TextAlign.center,
            ),
          ),
          if (last != null)
            FilledButton.icon(
              style: FilledButton.styleFrom(minimumSize: big),
              onPressed: () => _pick(null),
              icon: const Icon(Icons.navigation),
              label: Text('Вести: $last'),
            ),
          for (final (place, label, icon) in _places)
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(minimumSize: big),
              onPressed: () => _pick(place),
              icon: Icon(icon),
              label: Text(label),
            ),
          TextField(
            controller: _other,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _findOther(),
            decoration: InputDecoration(
              labelText: 'Другое место',
              hintText: 'Например, кафе',
              border: const OutlineInputBorder(),
              suffixIcon: IconButton(
                tooltip: 'Найти',
                icon: const Icon(Icons.search),
                onPressed: _findOther,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
