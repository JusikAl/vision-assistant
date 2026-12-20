import java.util.Properties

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

dependencies {
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.23.2")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    implementation("net.java.dev.jna:jna:5.18.1@aar")
    implementation("com.alphacephei:vosk-android:0.3.75@aar")
}
