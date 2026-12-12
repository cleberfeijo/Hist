pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        // Espelho do Maven Central mantido pelo Google, antes do mavenCentral():
        // o Maven Central limita requisições por IP e os runners compartilhados
        // do GitHub Actions estouram esse limite com frequência (erros 429/403,
        // que o Gradle relata como "not found"). O que faltar no espelho ainda
        // é buscado no Maven Central original. (O bloco pluginManagement é
        // avaliado isolado, por isso a URL se repete abaixo.)
        maven("https://maven-central.storage-download.googleapis.com/maven2/") {
            name = "MavenCentralGoogleMirror"
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        // Mesmo espelho do pluginManagement acima.
        maven("https://maven-central.storage-download.googleapis.com/maven2/") {
            name = "MavenCentralGoogleMirror"
        }
        mavenCentral()
    }
}

rootProject.name = "Hist"
include(":app")
