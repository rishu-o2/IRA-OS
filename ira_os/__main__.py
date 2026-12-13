from .envfile import load_env_file

load_env_file()

from .app import main  # noqa: E402  (settings must be loaded first)

if __name__ == "__main__":
    main()
