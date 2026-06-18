import os
import sys
import time
import json
import signal

def parse_interval(interval_str):
    try:
        if interval_str.endswith('s'):
            return int(interval_str[:-1])
        elif interval_str.endswith('m'):
            return int(interval_str[:-1]) * 60
        elif interval_str.endswith('h'):
            return int(interval_str[:-1]) * 3600
        return int(interval_str)
    except Exception:
        return 10  # default to 10 seconds

def parse_yaml(yaml_path):
    try:
        import yaml
        with open(yaml_path, 'r') as f:
            return yaml.safe_load(f)
    except ImportError:
        config = {}
        if os.path.exists(yaml_path):
            with open(yaml_path, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    if ':' in line:
                        k, v = line.split(':', 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        config[k] = v
        return config

running = True

def handle_exit(signum, frame):
    global running
    print(f"\n[SYSTEM] Received signal {signum}. Shutting down agent gracefully...", flush=True)
    running = False

def main():
    signal.signal(signal.SIGTERM, handle_exit)
    signal.signal(signal.SIGINT, handle_exit)

    print("==================================================", flush=True)
    print("    AGENTFARM SANDBOXED AGENT RUNTIME STARTING   ", flush=True)
    print("==================================================", flush=True)

    config_path = "/app/config.yaml"
    skill_path = os.environ.get("AGENT_CONFIG_SKILL_PATH", "/app/SKILL.md")

    if not os.path.exists(config_path):
        print(f"[ERROR] Config file not found at {config_path}!", flush=True)
        sys.exit(1)

    config = parse_yaml(config_path)
    agent_name = config.get("agent_name", "unknown-agent")
    engine = config.get("engine", "unknown-engine")
    provider = config.get("provider", "unknown-provider")
    model = config.get("model", "unknown-model")
    channel = config.get("channel", "unknown-channel")
    interval_str = config.get("heartbeat_interval", "5m")
    interval_sec = parse_interval(interval_str)

    # Scale interval for faster testing in simulation
    if os.environ.get("AGENTFARM_DEBUG_MODE") == "true":
        print("[DEBUG] Scaling down heartbeat interval for simulation.", flush=True)
        interval_sec = max(2, interval_sec // 60)

    print(f"[BOOT] Agent Name       : {agent_name}", flush=True)
    print(f"[BOOT] Engine           : {engine}", flush=True)
    print(f"[BOOT] Provider         : {provider}", flush=True)
    print(f"[BOOT] Model            : {model}", flush=True)
    print(f"[BOOT] Channel          : {channel}", flush=True)
    print(f"[BOOT] Heartbeat (sec)  : {interval_sec}s (parsed from {interval_str})", flush=True)
    
    # Load and print SKILL.md
    if os.path.exists(skill_path):
        with open(skill_path, 'r') as f:
            skill_content = f.read().strip()
        print(f"[BOOT] Loaded SKILL.md from {skill_path} ({len(skill_content)} chars)", flush=True)
        print("----- SKILL START -----", flush=True)
        print(skill_content, flush=True)
        print("----- SKILL END -----", flush=True)
    else:
        print(f"[WARN] SKILL.md not found at {skill_path}!", flush=True)

    # Load cron.json if it exists
    cron_path = "/app/cron.json"
    if os.path.exists(cron_path):
        try:
            with open(cron_path, 'r') as f:
                cron_data = json.load(f)
            print(f"[BOOT] Loaded cron.json. Registered tasks: {list(cron_data.keys())}", flush=True)
        except Exception as e:
            print(f"[BOOT] Error reading cron.json: {e}", flush=True)

    # SPECIFIC AGENT LOGIC MOCKS
    if agent_name == "devsecops-scanner":
        workspace_path = "/workspace"
        if os.path.exists(workspace_path):
            print(f"[SCANNER] Initiating secret audit on read-only mount: {workspace_path}", flush=True)
            # Simulate a secrets audit finding on cluster.yaml
            cluster_yaml_path = os.path.join(workspace_path, "agent-farm-ops", "cluster.yaml")
            if os.path.exists(cluster_yaml_path):
                print(f"[SCANNER] [AUDIT] Auditing {cluster_yaml_path}...", flush=True)
                print(f"[SCANNER] [ALERT] Found plaintext credentials in cluster.yaml!", flush=True)
                print(f"[SCANNER] [ALERT]   Key: telegram_bot_token | Value: placeholder-token-123456", flush=True)
            else:
                print(f"[SCANNER] [AUDIT] cluster.yaml not found under {workspace_path}/agent-farm-ops", flush=True)
        else:
            print(f"[SCANNER] Error: Mounted workspace directory {workspace_path} not found!", flush=True)

    elif agent_name == "doc-validator":
        settings_path = "/app/docs-settings.json"
        if os.path.exists(settings_path):
            try:
                with open(settings_path, 'r') as f:
                    settings = json.load(f)
                print(f"[DOC-LINT] Loaded settings. Lint rules: {settings.get('lint_rules')}", flush=True)
            except Exception as e:
                print(f"[DOC-LINT] Error reading settings: {e}", flush=True)

        docs_path = "/docs"
        if os.path.exists(docs_path):
            print(f"[DOC-LINT] Scanning docs mount: {docs_path}", flush=True)
            # Walk directory and discover markdown files
            md_files = []
            for root_dir, dirs, files in os.walk(docs_path):
                for file in files:
                    if file.endswith(".md"):
                        full_p = os.path.join(root_dir, file)
                        rel_p = os.path.relpath(full_p, docs_path)
                        md_files.append(rel_p)
            print(f"[DOC-LINT] Found {len(md_files)} markdown files: {md_files}", flush=True)
            
            # Dynamically compile index
            index_path = os.path.join(docs_path, "index.md")
            try:
                with open(index_path, "w") as idx:
                    idx.write("# AgentFarm Documentation Index\n\n")
                    idx.write("This index is dynamically compiled by the `doc-validator` agent.\n\n")
                    idx.write("## Discovered Specifications:\n")
                    for f in sorted(md_files):
                        if f != "index.md":
                            idx.write(f"- [{f}]({f})\n")
                print(f"[DOC-LINT] Dynamically generated doc index at: {index_path}", flush=True)
            except Exception as e:
                print(f"[DOC-LINT] Failed to generate index: {e}", flush=True)
        else:
            print(f"[DOC-LINT] Error: Docs directory {docs_path} not found!", flush=True)

    print("[SYSTEM] Agent initialized. Entering execution loop...", flush=True)
    
    last_heartbeat = 0
    while running:
        now = time.time()
        if now - last_heartbeat >= interval_sec:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [HEARTBEAT - {agent_name}] Status: ACTIVE | Provider: {provider} | Model: {model} | Channel: {channel}", flush=True)
            last_heartbeat = now
        time.sleep(1)

    print(f"[SYSTEM] Agent {agent_name} terminated safely.", flush=True)

if __name__ == "__main__":
    main()
