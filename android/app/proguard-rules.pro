# Required by Vosk/JNA direct native registration and reflection.
-keep class com.sun.jna.** { *; }
-keepclassmembers class * extends com.sun.jna.** { public *; }
-keep class org.vosk.** { *; }
# ONNX JNI looks up TensorInfo/OnnxJavaType constructors and fields by name.
# Keeping only native methods is insufficient: R8 otherwise removes these types.
-keep class ai.onnxruntime.** { *; }
-dontwarn java.awt.**
