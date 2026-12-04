import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from ai import llm_client
from core import memory


def load_dotenv_file(env_path: str | None = None) -> None:
    """Charge un fichier .env simple (KEY=VALUE) dans os.environ sans écraser l'existant."""
    if env_path is None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        env_path = os.path.join(base_dir, ".env")

    if not os.path.isfile(env_path):
        return

    with open(env_path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


def bootstrap_ai_config() -> None:
    """Initialise le moteur IA depuis .env / variables d'env, puis data/ai_settings.json."""
    load_dotenv_file()
    saved = memory.load_ai_settings()

    env_key = (
        os.getenv("API_KEY")
        or os.getenv("INFINITALE_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or ""
    ).strip()
    env_base = (
        os.getenv("API_BASE")
        or os.getenv("INFINITALE_API_BASE")
        or ""
    ).strip()
    env_model = (
        os.getenv("MODEL")
        or os.getenv("INFINITALE_MODEL")
        or ""
    ).strip()

    api_key = env_key or saved.get("api_key", "")
    api_base = env_base or saved.get("api_base") or llm_client.DEFAULT_REMOTE_BASE
    model = env_model or saved.get("model", "")
    provider = saved.get("provider") or ("remote" if api_key else "auto")

    llm_client.configure_llm(
        provider=provider,
        api_key=api_key,
        api_base=api_base,
        model=model,
    )


def ensure_ollama_running() -> bool:
    """Tente de démarrer Ollama uniquement si le mode local est actif."""
    cfg = llm_client.get_llm_config()
    if cfg["effective_provider"] == "remote":
        return True

    try:
        urllib.request.urlopen("http://127.0.0.1:11434/", timeout=2)
        return True
    except (urllib.error.URLError, ConnectionError):
        pass

    try:
        print("Démarrage du service Ollama en arrière-plan...")
        flags = 0x08000000 if os.name == "nt" else 0
        subprocess.Popen(["ollama", "serve"], creationflags=flags)
        time.sleep(2)
        return True
    except FileNotFoundError:
        print(
            "Info : Ollama introuvable localement. "
            "Ajoutez API_KEY=\"...\" dans .env ou ouvrez 'Configuration IA' dans le jeu."
        )
        return False
    except Exception as e:
        print(f"Avertissement lors du lancement de Ollama : {e}")
        return False


def run_game() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    bootstrap_ai_config()
    ensure_ollama_running()
    try:
        from ui.app import InfinitaleApp
    except ImportError as e:
        print(f"Erreur d'importation : {e}")
        print("Veuillez exécuter : pip install textual rich-pixels pillow")
        sys.exit(1)

    app = InfinitaleApp()
    app.run()


if __name__ == "__main__":
    run_game()