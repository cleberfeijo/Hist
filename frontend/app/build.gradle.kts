import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
}

// Configuração local (não versionada): local.properties, com fallback para variáveis de ambiente.
val localProps = Properties().apply {
    val file = rootProject.file("local.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

fun localConfig(name: String): String? =
    localProps.getProperty(name)?.takeIf { it.isNotBlank() }
        ?: System.getenv(name)?.takeIf { it.isNotBlank() }

fun String.asBuildConfigString(): String =
    "\"" + replace("\\", "\\\\").replace("\"", "\\\"") + "\""

val defaultDebugBaseUrl = "http://10.0.2.2:8080/v1/"

android {
    namespace = "br.uff.hist"
    compileSdk = 36

    defaultConfig {
        applicationId = "br.uff.hist"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"

        manifestPlaceholders["MAPS_API_KEY"] = localConfig("MAPS_API_KEY") ?: "MISSING_KEY"
    }

    val keystorePath = localConfig("HIST_KEYSTORE_PATH")
    if (keystorePath != null && !file(keystorePath).exists()) {
        logger.warn("HIST_KEYSTORE_PATH ($keystorePath) não existe: o release será gerado sem assinatura.")
    }
    signingConfigs {
        if (keystorePath != null && file(keystorePath).exists()) {
            val required = listOf("HIST_KEYSTORE_PASSWORD", "HIST_KEY_ALIAS", "HIST_KEY_PASSWORD")
            val missing = required.filter { localConfig(it) == null }
            if (missing.isNotEmpty()) {
                throw GradleException(
                    "HIST_KEYSTORE_PATH aponta para uma keystore, mas faltam: ${missing.joinToString(", ")}. " +
                        "Defina-as em local.properties ou no ambiente (ou remova HIST_KEYSTORE_PATH para gerar o release sem assinatura).",
                )
            }
            create("release") {
                storeFile = file(keystorePath)
                storePassword = localConfig("HIST_KEYSTORE_PASSWORD")
                keyAlias = localConfig("HIST_KEY_ALIAS")
                keyPassword = localConfig("HIST_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        debug {
            // Emulador acessa o host pelo 10.0.2.2.
            // HIST_DEBUG_API_BASE_URL permite apontar o debug para outro host (ex.: aparelho físico).
            val debugBaseUrl = localConfig("HIST_DEBUG_API_BASE_URL") ?: defaultDebugBaseUrl
            buildConfigField("String", "API_BASE_URL", debugBaseUrl.asBuildConfigString())
            buildConfigField("String", "DEFAULT_DEBUG_API_BASE_URL", defaultDebugBaseUrl.asBuildConfigString())
        }
        release {
            val releaseBaseUrl = localConfig("HIST_API_BASE_URL") ?: "https://api.hist.invalid/v1/"
            buildConfigField("String", "API_BASE_URL", releaseBaseUrl.asBuildConfigString())
            buildConfigField("String", "DEFAULT_DEBUG_API_BASE_URL", defaultDebugBaseUrl.asBuildConfigString())
            isMinifyEnabled = false
            signingConfigs.findByName("release")?.let { signingConfig = it }
        }
    }

    buildFeatures {
        buildConfig = true
        compose = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.core.splashscreen)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.process)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.datastore.preferences)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons.extended)
    debugImplementation(libs.androidx.compose.ui.tooling)

    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)
    implementation(libs.androidx.hilt.navigation.compose)

    implementation(libs.retrofit)
    implementation(libs.retrofit.converter.kotlinx.serialization)
    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)

    implementation(libs.coil.compose)
    implementation(libs.coil.network.okhttp)

    implementation(libs.maps.compose)
    implementation(libs.play.services.maps)
    implementation(libs.play.services.location)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.turbine)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.androidx.test.ext.junit)
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
}

// Robolectric: os jars do Android (um por SDK usado nos testes) são baixados
// pelo Gradle, com cache e retentativas, e entregues ao Robolectric pela
// propriedade `robolectric.dependency.dir`. Sem isso, o Robolectric baixa os
// jars do Maven Central durante o próprio teste, e uma falha de rede derruba
// todas as classes de teste que usam Robolectric (o que aconteceu no CI).
// Ao subir a versão do Robolectric ou testar outro SDK, atualize os jars em
// gradle/libs.versions.toml e na lista abaixo.
val robolectricSdkJars = listOf(
    libs.robolectric.android.all.sdk35,
    libs.robolectric.android.all.sdk30,
)

// Uma configuração por jar: todos são versões do mesmo artefato
// (org.robolectric:android-all-instrumented), e numa configuração só o Gradle
// resolveria o "conflito" mantendo apenas a versão mais nova.
val robolectricSdkJarConfigurations = robolectricSdkJars.mapIndexed { index, jar ->
    configurations.create("robolectricSdkJar$index") {
        isCanBeConsumed = false
        isCanBeResolved = true
        isTransitive = false
        attributes {
            attribute(Usage.USAGE_ATTRIBUTE, objects.named(Usage.JAVA_RUNTIME))
            attribute(Category.CATEGORY_ATTRIBUTE, objects.named(Category.LIBRARY))
        }
    }.also { configuration -> dependencies.addProvider(configuration.name, jar) }
}

// Nomes de arquivo que o Robolectric procura: <artifactId>-<versão>.jar.
val expectedRobolectricSdkJarNames = robolectricSdkJars.map { jar ->
    jar.get().let { "${it.name}-${it.version}.jar" }
}

val robolectricSdkDir = layout.buildDirectory.dir("robolectric-sdk-jars")

val syncRobolectricSdkJars by tasks.registering(Sync::class) {
    from(robolectricSdkJarConfigurations)
    into(robolectricSdkDir)
    val expectedNames = expectedRobolectricSdkJarNames
    val outputDir = robolectricSdkDir
    doLast {
        val dir = outputDir.get().asFile
        val missing = expectedNames.filterNot { dir.resolve(it).isFile }
        if (missing.isNotEmpty()) {
            throw GradleException(
                "Jars do Robolectric ausentes em $dir: $missing. " +
                    "Confira as versões em gradle/libs.versions.toml.",
            )
        }
    }
}

tasks.withType<Test>().configureEach {
    inputs.files(syncRobolectricSdkJars)
        .withPropertyName("robolectricSdkJars")
        .withPathSensitivity(PathSensitivity.NAME_ONLY)
    systemProperty("robolectric.dependency.dir", robolectricSdkDir.get().asFile.absolutePath)
}
