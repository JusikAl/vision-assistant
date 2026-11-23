import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'package:http/http.dart' as http;

import 'app_config.dart';
import 'object_labels.dart';

class CameraPage extends StatefulWidget {
  const CameraPage({super.key});

  @override
  State<CameraPage> createState() => _CameraPageState();
}

class _CameraPageState extends State<CameraPage> {
  File? image;
  int? imageWidth;
  int? imageHeight;

  final ImagePicker picker = ImagePicker();

  bool isLoading = false;
  String? errorMessage;
  List<dynamic> detections = [];

  // Адрес сервера автоматически берётся из AppConfig.
  String get apiUrl => AppConfig.detectUrl;

  Future<void> pickImage(ImageSource source) async {
    try {
      final pickedFile = await picker.pickImage(source: source);

      if (pickedFile == null) return;

      final file = File(pickedFile.path);
      final bytes = await file.readAsBytes();
      final decoded = await decodeImageFromList(bytes);

      final width = decoded.width;
      final height = decoded.height;
      decoded.dispose();

      if (!mounted) return;

      setState(() {
        image = file;
        imageWidth = width;
        imageHeight = height;
        detections = [];
        errorMessage = null;
      });
    } catch (e) {
      if (!mounted) return;

      setState(() {
        errorMessage = 'Не удалось открыть изображение';
      });
    }
  }

  Future<void> detectObjects() async {
    if (image == null || isLoading) return;

    setState(() {
      isLoading = true;
      errorMessage = null;
      detections = [];
    });

    try {
      final request = http.MultipartRequest('POST', Uri.parse(apiUrl));

      request.files.add(await http.MultipartFile.fromPath('file', image!.path));

      final response = await http.Response.fromStream(await request.send())
          .timeout(const Duration(seconds: 60));

      if (response.statusCode != 200) {
        throw Exception('Ошибка сервера: ${response.statusCode}');
      }

      final data = jsonDecode(response.body) as Map<String, dynamic>;

      final result = data['detections'] as List<dynamic>;

      if (!mounted) return;

      setState(() {
        detections = result;
      });
    } on SocketException {
      if (!mounted) return;

      setState(() {
        errorMessage = 'Сервер недоступен. Проверьте соединение.';
      });
    } on HttpException {
      if (!mounted) return;

      setState(() {
        errorMessage = 'Ошибка соединения';
      });
    } catch (e) {
      if (!mounted) return;

      setState(() {
        errorMessage = 'Не удалось обработать изображение. Повторите попытку.';
      });
    } finally {
      if (mounted) {
        setState(() {
          isLoading = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Обнаружение на снимке')),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SizedBox(
                height: 300,
                width: double.infinity,
                child: image != null
                    ? Stack(
                        fit: StackFit.expand,
                        children: [
                          Image.file(
                            image!,
                            fit: BoxFit.contain,
                            semanticLabel: 'Выбранный снимок',
                          ),
                          if (detections.isNotEmpty &&
                              imageWidth != null &&
                              imageHeight != null)
                            CustomPaint(
                              painter: DetectionPainter(
                                imageWidth: imageWidth!,
                                imageHeight: imageHeight!,
                                detections: detections,
                              ),
                            ),
                        ],
                      )
                    : const Center(child: Text('Изображение не выбрано')),
              ),

              const SizedBox(height: 16),

              Row(
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  ElevatedButton.icon(
                    onPressed: isLoading
                        ? null
                        : () => pickImage(ImageSource.camera),
                    icon: const Icon(Icons.camera_alt),
                    label: const Text('Камера'),
                  ),
                  ElevatedButton.icon(
                    onPressed: isLoading
                        ? null
                        : () => pickImage(ImageSource.gallery),
                    icon: const Icon(Icons.photo_library),
                    label: const Text('Галерея'),
                  ),
                ],
              ),

              const SizedBox(height: 12),

              ElevatedButton.icon(
                onPressed: image == null || isLoading ? null : detectObjects,
                icon: const Icon(Icons.search),
                label: Text(isLoading ? 'Обнаружение…' : 'Найти объекты'),
              ),

              if (isLoading) ...[
                const SizedBox(height: 16),
                const Center(child: CircularProgressIndicator()),
                const SizedBox(height: 8),
                const Text(
                  'Обрабатываю изображение…',
                  textAlign: TextAlign.center,
                ),
              ],

              if (errorMessage != null) ...[
                const SizedBox(height: 16),
                Text(
                  'Ошибка: $errorMessage',
                  style: const TextStyle(color: Colors.red),
                ),
              ],

              if (!isLoading &&
                  errorMessage == null &&
                  detections.isNotEmpty) ...[
                const SizedBox(height: 20),

                Text(
                  'Найдено объектов: ${detections.length}',
                  style: Theme.of(context).textTheme.titleLarge,
                ),

                const SizedBox(height: 8),

                ...detections.map((item) {
                  final detection = item as Map<String, dynamic>;

                  final name = russianObjectLabel(
                    detection['class_name']?.toString() ?? '',
                  );

                  final confidence = (detection['confidence'] as num)
                      .toDouble();

                  final bbox = detection['bbox'] as List<dynamic>;

                  return Card(
                    child: ListTile(
                      leading: const Icon(
                        Icons.visibility,
                        color: Colors.green,
                      ),
                      title: Text(name),
                      subtitle: Text(
                        'Уверенность: '
                        '${(confidence * 100).toStringAsFixed(1)}%\n'
                        'Границы: ${bbox.map((v) => (v as num).toStringAsFixed(1)).join(', ')}',
                      ),
                      isThreeLine: true,
                    ),
                  );
                }),
              ],

              if (!isLoading &&
                  errorMessage == null &&
                  image != null &&
                  detections.isEmpty) ...[
                const SizedBox(height: 16),
                const Text(
                  'Объекты пока не найдены. '
                  'Нажмите «Найти объекты».',
                  textAlign: TextAlign.center,
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class DetectionPainter extends CustomPainter {
  final int imageWidth;
  final int imageHeight;
  final List<dynamic> detections;

  DetectionPainter({
    required this.imageWidth,
    required this.imageHeight,
    required this.detections,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final scaleX = size.width / imageWidth;
    final scaleY = size.height / imageHeight;

    final actualScale = scaleX < scaleY ? scaleX : scaleY;

    final offsetX = (size.width - imageWidth * actualScale) / 2;

    final offsetY = (size.height - imageHeight * actualScale) / 2;

    final boxPaint = Paint()
      ..color = Colors.greenAccent
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3;

    final labelPaint = Paint()
      ..color = Colors.green.shade800
      ..style = PaintingStyle.fill;

    for (final item in detections) {
      final detection = item as Map<String, dynamic>;

      final bbox = detection['bbox'] as List<dynamic>;

      if (bbox.length < 4) continue;

      final x1 = (bbox[0] as num).toDouble() * actualScale + offsetX;

      final y1 = (bbox[1] as num).toDouble() * actualScale + offsetY;

      final x2 = (bbox[2] as num).toDouble() * actualScale + offsetX;

      final y2 = (bbox[3] as num).toDouble() * actualScale + offsetY;

      final rect = Rect.fromLTRB(x1, y1, x2, y2);

      canvas.drawRect(rect, boxPaint);

      final name = russianObjectLabel(
        detection['class_name']?.toString() ?? '',
      );

      final confidence = (detection['confidence'] as num?)?.toDouble() ?? 0.0;

      final textPainter = TextPainter(
        text: TextSpan(
          text: '$name ${(confidence * 100).toStringAsFixed(0)}%',
          style: const TextStyle(
            color: Colors.white,
            fontSize: 13,
            fontWeight: FontWeight.bold,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout(maxWidth: size.width);

      final labelTop = (y1 - textPainter.height - 8)
          .clamp(0.0, size.height)
          .toDouble();

      final labelLeft = x1.clamp(0.0, size.width).toDouble();

      final labelRect = Rect.fromLTWH(
        labelLeft,
        labelTop,
        (textPainter.width + 10).clamp(0.0, size.width - labelLeft).toDouble(),
        (textPainter.height + 6).clamp(0.0, size.height - labelTop).toDouble(),
      );

      canvas.drawRect(labelRect, labelPaint);

      textPainter.paint(canvas, Offset(labelRect.left + 5, labelRect.top + 3));
    }
  }

  @override
  bool shouldRepaint(covariant DetectionPainter oldDelegate) {
    return oldDelegate.imageWidth != imageWidth ||
        oldDelegate.imageHeight != imageHeight ||
        oldDelegate.detections != detections;
  }
}
