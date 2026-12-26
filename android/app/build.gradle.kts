import org.gradle.process.ExecOperations
import javax.inject.Inject

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

/** The Python that compiles the app's: its version must be the one the app
 *  carries (see chaquopy.defaultConfig.version). */
val hostPython = providers.gradleProperty("getcases.python")
    .orElse(providers.environmentVariable("GETCASES_PYTHON"))
    .orElse("python")

/** The desktop app's modules this one runs (see tools/gather_python.py). */
abstract class GatherPython @Inject constructor(
    private val exec: ExecOperations,
) : DefaultTask() {
    @get:Internal abstract val repo: DirectoryProperty

    /** Every module and index the desktop app has: what may be gathered. */
    @get:InputFiles @get:PathSensitive(PathSensitivity.NAME_ONLY)
    abstract val desktop: ConfigurableFileCollection

    @get:InputDirectory @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val own: DirectoryProperty

    @get:InputFile @get:PathSensitive(PathSensitivity.NAME_ONLY)
    abstract val script: RegularFileProperty

    @get:Input abstract val python: Property<String>

    @get:OutputDirectory abstract val out: DirectoryProperty

    @TaskAction
    fun gather() {
        exec.exec {
            commandLine(
                python.get(), "-X", "utf8", script.get().asFile.path,
                repo.get().asFile.path, own.get().asFile.path,
                out.get().asFile.path,
            )
        }
    }
}

val gathered = layout.buildDirectory.dir("desktop-python")
val repoRoot = rootProject.layout.projectDirectory.dir("..")
val gatherPython = tasks.register<GatherPython>("gatherPython") {
    repo.set(repoRoot)
    desktop.from(fileTree(repoRoot) {
        include("*.py", "*.tsv.gz")
        exclude("test_*.py")
    })
    own.set(layout.projectDirectory.dir("src/main/python"))
    script.set(rootProject.layout.projectDirectory
        .file("tools/gather_python.py"))
    python.set(hostPython)
    out.set(gathered)
}

android {
    namespace = "com.getcases.android"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.getcases.android"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            // The key every build of this computer signs with: enough to
            // install it from a file, not to publish it.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

kotlin { jvmToolchain(17) }

chaquopy {
    defaultConfig {
        version = "3.14"
        buildPython(hostPython.get())
        pip {
            install("requests")
            install("beautifulsoup4")
        }
        // The indexes are opened as files beside the modules that read them.
        extractPackages("*")
    }
    sourceSets {
        getByName("main") { srcDir(gathered.get().asFile) }
    }
}
// Chaquopy takes the folder, not the task that fills it.
tasks.matching { it.name.matches(Regex("merge\\w+PythonSources")) }
    .configureEach { dependsOn(gatherPython) }

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.11.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.4")
    implementation("androidx.webkit:webkit:1.14.0")
}
