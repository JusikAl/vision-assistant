"""Create an isolated, password-protected PostgreSQL development cluster on Windows.

Never connects to or changes the installed PostgreSQL service. No administrator needed.
"""
import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", default=r"C:\Program Files\PostgreSQL\18\bin")
    parser.add_argument("--port", type=int, default=55432)
    parser.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    binary = Path(args.bin)
    state = ROOT / ".postgres-local"
    data = state / "data"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def run(name, *values, check=True):
        return subprocess.run([str(binary / (name + (".exe" if os.name == "nt" else ""))), *map(str, values)],
                              check=check, creationflags=flags)

    if not (binary / ("initdb.exe" if os.name == "nt" else "initdb")).is_file():
        sys.exit("PostgreSQL binaries not found. Install PostgreSQL 14+ and pass --bin PATH.")
    if args.stop:
        run("pg_ctl", "-D", data, "-m", "fast", "stop")
        return
    state.mkdir(exist_ok=True)
    env_file = ROOT / ".env"
    if not (data / "PG_VERSION").exists():
        if env_file.exists():
            sys.exit("web/.env already exists. Configure its database manually; this helper will not overwrite it.")
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", args.port)) == 0:
                sys.exit(f"Port {args.port} is occupied. Choose --port with an unused port.")
        password = secrets.token_urlsafe(40)
        (state / "bootstrap-password").write_text(password, encoding="utf-8")
        run("initdb", "-D", data, "-U", "web_bootstrap", "--encoding=UTF8", "--locale=C",
            "--auth=scram-sha-256", "--pwfile", state / "bootstrap-password")
        with (data / "postgresql.conf").open("a", encoding="utf-8") as stream:
            stream.write(f"\nlisten_addresses = '127.0.0.1'\nport = {args.port}\n")
        env = (ROOT / ".env.example").read_text(encoding="utf-8")
        env = env.replace("replace-with-a-long-random-secret", secrets.token_urlsafe(64))
        env = env.replace("replace-with-a-database-password", secrets.token_urlsafe(40))
        env = env.replace("POSTGRES_PORT=55432", f"POSTGRES_PORT={args.port}")
        env_file.write_text(env, encoding="utf-8")
    if run("pg_ctl", "-D", data, "status", check=False).returncode:
        run("pg_ctl", "-D", data, "-l", state / "server.log", "-w", "start")
    from dotenv import dotenv_values
    import psycopg
    from psycopg import sql
    values = dotenv_values(env_file)
    with psycopg.connect(host="127.0.0.1", port=args.port, dbname="postgres", user="web_bootstrap",
                         password=(state / "bootstrap-password").read_text(encoding="utf-8"),
                         autocommit=True) as connection:
        if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (values["POSTGRES_USER"],)).fetchone():
            connection.execute(sql.SQL("CREATE ROLE {} LOGIN CREATEDB PASSWORD {}").format(
                sql.Identifier(values["POSTGRES_USER"]), sql.Literal(values["POSTGRES_PASSWORD"])))
        if not connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (values["POSTGRES_DB"],)).fetchone():
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(values["POSTGRES_DB"]), sql.Identifier(values["POSTGRES_USER"])))
    print(f"Isolated PostgreSQL ready on 127.0.0.1:{args.port}. Credentials are in ignored web/.env.")


if __name__ == "__main__":
    main()
