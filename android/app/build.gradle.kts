import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.Properties
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val betaSigningFile = file(providers.environmentVariable("AI_NAV_SIGNING_PROPERTIES")
    .getOrElse("${System.getProperty("user.home")}/.android/ai-navigation-assistant-beta/signing.properties"))
val betaSigning = Properties().apply {
    if (betaSigningFile.isFile) betaSigningFile.inputStream().use { load(it) }
}

android {
    namespace = "kz.navisense.app"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "kz.navisense.app"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = 26
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        versionCode = flutter.versionCode
        versionName = flutter.versionName
        ndk { abiFilters.add("arm64-v8a") }
    }

    signingConfigs {
        create("beta") {
            if (betaSigningFile.isFile) {
                storeFile = file(betaSigning.getProperty("storeFile"))
                storePassword = betaSigning.getProperty("storePassword")
                keyAlias = betaSigning.getProperty("keyAlias")
                keyPassword = betaSigning.getProperty("keyPassword")
            }
        }
    }
    buildTypes {
        // Same key as release, so a profile build updates the installed app in
        // place. With the debug key Flutter would uninstall the app first and
        // its logs and settings would be lost.
        if (betaSigningFile.isFile) {
            getByName("profile") { signingConfig = signingConfigs.getByName("beta") }
        }
        release {
            signingConfig = signingConfigs.getByName("beta")
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
    packaging {
        jniLibs.excludes += setOf("**/armeabi-v7a/**", "**/x86/**", "**/x86_64/**")
    }
}

gradle.taskGraph.whenReady {
    if (allTasks.any { it.project == project &&
        (it.name == "assembleRelease" || it.name == "bundleRelease" || it.name == "packageRelease") }) {
        check(betaSigningFile.isFile && listOf("storeFile", "storePassword", "keyAlias", "keyPassword")
            .all { !betaSigning.getProperty(it).isNullOrBlank() }) {
            "Permanent beta signing is required. Run tool/create_beta_key.ps1 or set AI_NAV_SIGNING_PROPERTIES."
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

/**
 * Corrects a read past the end of an array in libvosk.so 0.3.75 (arm64), the
 * newest version. It crashed the app during voice commands (SIGSEGV on thread
 * vosk-audio, 2026-12-21). LabelReachable::LowerBound in Vosk's OpenFst
 * (fst/label-reachable.h, "Quick matching first") looks at arcs `begin` and
 * `begin + 1` without checking that they exist. With the checks below the
 * answer is the same and nothing outside the array is read.
 *
 * Another Vosk version stops the build here: look whether label-reachable.h
 * still has this shortcut, then remove this task or find the new places.
 */
abstract class FixVoskTask : DefaultTask() {
    @get:InputFiles
    @get:PathSensitive(PathSensitivity.NONE)
    abstract val original: ConfigurableFileCollection

    @get:OutputFile
    abstract val fixed: RegularFileProperty

    @TaskAction
    fun fix() = ZipFile(original.singleFile).use { source ->
        checkNotNull(source.getEntry(LIBRARY)) { "$LIBRARY not found" }
        ZipOutputStream(fixed.get().asFile.outputStream().buffered()).use { target ->
            for (entry in source.entries()) {
                target.putNextEntry(ZipEntry(entry.name).apply { time = entry.time })
                val bytes = source.getInputStream(entry).use { it.readBytes() }
                target.write(if (entry.name == LIBRARY) corrected(bytes) else bytes)
                target.closeEntry()
            }
        }
    }

    private fun corrected(bytes: ByteArray): ByteArray {
        check(sha256(bytes) == ORIGINAL) { "libvosk.so is not the known 0.3.75 file: see FixVoskTask" }
        val code = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        for ((offset, old, new) in PATCH) {
            check(code.getInt(offset) == old.toInt()) { "Unexpected instruction at $offset" }
            code.putInt(offset, new.toInt())
        }
        check(sha256(bytes) == FIXED) { "Corrected libvosk.so has an unexpected checksum" }
        return bytes
    }

    private fun sha256(bytes: ByteArray) =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    companion object {
        const val LIBRARY = "jni/arm64-v8a/libvosk.so"
        const val ORIGINAL = "06965ebb4e5eb3a9e4a815755e178d9553392e3fe8d3d368ac46952ad3694173"
        /** Also checked in the finished APK by tool/verify_beta_apk.py. */
        const val FIXED = "0a92122320ccdf9beefef13df818e89a712b3682687929464a14e43631562b6f"

        /** File offset, old instruction, new instruction. */
        val PATCH = listOf(
            // if (begin >= end) return begin, before the first arc is read. The
            // check stands where an unrolled copy of the search loop was.
            Triple(0x521b24, 0xb40002c8L, 0x1400006dL), // b check
            Triple(0x521cd8, 0xeb09027fL, 0xeb16027fL), // check: cmp begin, end
            Triple(0x521cdc, 0xaa0903f6L, 0x5400052aL), // b.ge return_begin
            Triple(0x521ce0, 0x5400076aL, 0xb4fff4e8L), // cbz x8 (the replaced one)
            Triple(0x521ce4, 0xeb1302c9L, 0x17ffff91L), // b back
            // if (begin + 1 >= end) go to the ordinary search, before the
            // second arc is read.
            Triple(0x521bac, 0xeb16027fL, 0x91000678L), // add second, begin, 1
            Triple(0x521bb0, 0x54000eaaL, 0xeb16031fL), // cmp second, end
            Triple(0x521bb4, 0x91000678L, 0x5400040aL), // b.ge search
            // Always the general loop: the unrolled copy is gone.
            Triple(0x521c20, 0xb5000108L, 0x14000008L), // b search
        )
    }
}

val voskOriginal = configurations.create("voskOriginal") { isCanBeConsumed = false }
val fixVosk = tasks.register<FixVoskTask>("fixVosk") {
    original.from(voskOriginal)
    fixed = layout.buildDirectory.file("vosk/vosk-android-0.3.75-fixed.aar")
}

dependencies {
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.23.2")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    implementation("net.java.dev.jna:jna:5.18.1@aar")
    voskOriginal("com.alphacephei:vosk-android:0.3.75@aar")
    implementation(files(fixVosk.flatMap { it.fixed }))
}
