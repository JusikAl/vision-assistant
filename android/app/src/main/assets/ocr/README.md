# Offline OCR models (PaddleOCR PP-OCRv5, Apache-2.0)

- `det.onnx` — PP-OCRv5_mobile_det (text detection)
- `rec_cyrillic.onnx` — cyrillic_PP-OCRv5_mobile_rec (Russian, Kazakh and other
  Cyrillic languages, plus Latin and digits)
- `rec_cyrillic_dict.txt` — its 850-character CTC dictionary (from
  inference.yml; class 0 is blank, the last class is a space)

Source: https://huggingface.co/PaddlePaddle (Paddle inference format),
converted with paddle2onnx 2.1.0 (paddlepaddle 3.1.1), opset 14.
Pipeline: android/app/src/main/kotlin/kz/navisense/app/OcrEngine.kt, the same
steps for a PC: tool/ocr/ocr_reference.py, quality: tool/ocr/ocr_bench.py.
