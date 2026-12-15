import argparse
import shutil
import subprocess
import sys

from .profiles import delete_profile, find_profile, load_profiles, parse_profile_source, save_profile


def _parser():
    parser = argparse.ArgumentParser(
        prog="rockettunnel",
        description="Manage portable SSH SOCKS tunnels on Linux.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List saved SSH profiles")
    import_command = commands.add_parser("import", help="Import an ssh:// URL, JSON profile, or rcktnl.site share link")
    import_command.add_argument("source", help="SSH URL, JSON profile, or HTTPS share URL")
    connect_command = commands.add_parser("connect", help="Start a local SOCKS5 tunnel")
    connect_command.add_argument("name", help="Saved profile name")
    commands.add_parser("remove", help="Remove a saved profile").add_argument("name")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "list":
            profiles = load_profiles()
            if not profiles:
                print("No profiles saved.")
            for profile in profiles:
                print(f"{profile.name}\t{profile.username}@{profile.host}:{profile.port}\tSOCKS 127.0.0.1:{profile.local_port}")
        elif args.command == "import":
            profile = parse_profile_source(args.source)
            path = save_profile(profile)
            print(f"Imported {profile.name!r} to {path}")
        elif args.command == "remove":
            delete_profile(args.name)
            print(f"Removed {args.name!r}")
        elif args.command == "connect":
            profile = find_profile(args.name)
            ssh = shutil.which("ssh")
            if not ssh:
                raise ValueError("OpenSSH client 'ssh' was not found; install it with your Linux distribution's package manager")
            command = [
                ssh,
                "-N",
                "-D",
                f"127.0.0.1:{profile.local_port}",
                "-p",
                str(profile.port),
                "-l",
                profile.username,
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "ServerAliveInterval=30",
            ]
            if profile.identity_file:
                command.extend(["-i", profile.identity_file])
            command.append(profile.host)
            print(f"Starting SOCKS5 proxy on 127.0.0.1:{profile.local_port}; press Ctrl+C to stop.")
            return subprocess.call(command)
    except (OSError, ValueError) as error:
        print(f"rockettunnel: {error}", file=sys.stderr)
        return 2
    return 0
