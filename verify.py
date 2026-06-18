#!/usr/bin/env python3
import os
import sys
import time
import shutil
import docker
from pathlib import Path

# ANSI colors for beautiful test logs
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"

def log_step(msg):
    print(f"\n{BOLD}{CYAN}=== {msg} ==={RESET}", flush=True)

def log_success(msg):
    print(f"{GREEN}✔ SUCCESS: {msg}{RESET}", flush=True)

def log_failure(msg):
    print(f"{RED}✘ FAILURE: {msg}{RESET}", flush=True)
    sys.exit(1)

def log_info(msg):
    print(f"{YELLOW}i INFO: {msg}{RESET}", flush=True)

def main():
    log_step("Starting AgentFarm E2E Developer Demo Verification Suite")
    
    # Init docker client
    client = docker.from_env()
    ops_dir = Path("./agent-farm-ops").resolve()
    workspace_dir = Path(".").resolve()
    
    # 1. Cleanup phase
    log_step("Phase 0: Cleaning up previous containers")
    cleaned = 0
    for container in client.containers.list(all=True):
        if container.name.startswith("agent__"):
            log_info(f"Removing old container {container.name}...")
            try:
                container.stop(timeout=2)
            except Exception:
                pass
            try:
                container.remove(force=True)
            except Exception:
                pass
            cleaned += 1
    
    # Clean up generated index.md on host if exists
    host_index = ops_dir / "index.md"
    if host_index.exists():
        host_index.unlink()
        log_info("Removed old generated host documentation index.md")
        
    log_success(f"Cleaned up {cleaned} container(s)")

    # 2. Run Daemon Reconciliation (Initial Spin up)
    log_step("Phase 1: Running Initial Reconciler")
    import subprocess
    cmd = [sys.executable, "daemon.py", "--ops-dir", str(ops_dir), "--once", "--debug"]
    log_info(f"Executing: {' '.join(cmd)}")
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        log_failure(f"Daemon run failed with exit code {result.returncode}")
    log_success("Initial reconciliation run complete")

    # 3. Verify Containers Exist and Are Running with correct bounds
    log_step("Phase 2: Verifying Spawned Containers and Hardware Bounds")
    
    # Check devsecops-scanner
    try:
        c_scanner = client.containers.get("agent__devsecops-scanner")
        log_success("Container 'agent__devsecops-scanner' is active")
        
        attrs = c_scanner.attrs
        # Verify status
        status = attrs['State']['Status']
        if status == 'running':
            log_success("agent__devsecops-scanner status is 'running'")
        else:
            log_failure(f"agent__devsecops-scanner status is '{status}', expected 'running'")

        # Verify NanoCpus limit (1.5 CPU cores = 1,500,000,000)
        nano_cpus = attrs['HostConfig']['NanoCpus']
        expected_nano_cpus = int(1.5 * 1_000_000_000)
        if nano_cpus == expected_nano_cpus:
            log_success(f"agent__devsecops-scanner CPU limit matches target: {nano_cpus} nano_cpus (1.5 cores)")
        else:
            log_failure(f"agent__devsecops-scanner CPU limit is {nano_cpus}, expected {expected_nano_cpus}")

        # Verify Memory limit (2G = 2147483648 bytes)
        mem = attrs['HostConfig']['Memory']
        expected_mem = 2 * 1024 * 1024 * 1024
        if mem == expected_mem:
            log_success(f"agent__devsecops-scanner Memory limit matches target: {mem} bytes (2.0 GB)")
        else:
            log_failure(f"agent__devsecops-scanner Memory limit is {mem}, expected {expected_mem}")

        # Verify host volume mapping (workspace -> /workspace, read-only)
        binds = attrs['HostConfig']['Binds']
        log_info(f"agent__devsecops-scanner volume binds: {binds}")
        found_workspace_bind = False
        for bind in binds:
            if "/workspace" in bind:
                if bind.endswith(":ro"):
                    found_workspace_bind = True
                    log_success("agent__devsecops-scanner workspace mount verified as read-only")
                else:
                    log_failure(f"workspace mount found but not read-only: {bind}")
        if not found_workspace_bind:
            log_failure("workspace mount not found in container binds")

    except docker.errors.NotFound:
        log_failure("Container 'agent__devsecops-scanner' not found")

    # Check doc-validator
    try:
        c_validator = client.containers.get("agent__doc-validator")
        log_success("Container 'agent__doc-validator' is active")
        
        attrs = c_validator.attrs
        # Verify status
        status = attrs['State']['Status']
        if status == 'running':
            log_success("agent__doc-validator status is 'running'")
        else:
            log_failure(f"agent__doc-validator status is '{status}', expected 'running'")

        # Verify NanoCpus limit (1.0 CPU cores = 1,000,000,000)
        nano_cpus = attrs['HostConfig']['NanoCpus']
        expected_nano_cpus = int(1.0 * 1_000_000_000)
        if nano_cpus == expected_nano_cpus:
            log_success(f"agent__doc-validator CPU limit matches target: {nano_cpus} nano_cpus (1.0 cores)")
        else:
            log_failure(f"agent__doc-validator CPU limit is {nano_cpus}, expected {expected_nano_cpus}")

        # Verify Memory limit (1G = 1073741824 bytes)
        mem = attrs['HostConfig']['Memory']
        expected_mem = 1 * 1024 * 1024 * 1024
        if mem == expected_mem:
            log_success(f"agent__doc-validator Memory limit matches target: {mem} bytes (1.0 GB)")
        else:
            log_failure(f"agent__doc-validator Memory limit is {mem}, expected {expected_mem}")

        # Verify host volume mapping (ops_dir -> /docs, read-write)
        binds = attrs['HostConfig']['Binds']
        log_info(f"agent__doc-validator volume binds: {binds}")
        found_docs_bind = False
        for bind in binds:
            if "/docs" in bind:
                if not bind.endswith(":ro"):
                    found_docs_bind = True
                    log_success("agent__doc-validator ops_dir mount verified as read-write")
                else:
                    log_failure(f"docs mount found but was read-only: {bind}")
        if not found_docs_bind:
            log_failure("docs mount not found in container binds")

    except docker.errors.NotFound:
        log_failure("Container 'agent__doc-validator' not found")

    # 4. Wait for a heartbeat and inspect logs
    log_step("Phase 3: Evaluating Agent Logs, Contexts & File Operations")
    log_info("Sleeping 5 seconds to allow logs to accumulate and doc index to compile...")
    time.sleep(5)

    # Fetch and check logs for devsecops-scanner
    scanner_logs = c_scanner.logs().decode('utf-8')
    print(f"\n--- agent__devsecops-scanner Logs ---\n{scanner_logs}\n--------------------------------")
    if "DevSecOps Vulnerability Scanner" in scanner_logs and "plaintext credentials in cluster.yaml!" in scanner_logs:
        log_success("agent__devsecops-scanner log verification passed (secrets scanner alerts active)")
    else:
        log_failure("agent__devsecops-scanner logs do not contain expected security alerts")

    # Fetch and check logs for doc-validator
    validator_logs = c_validator.logs().decode('utf-8')
    print(f"\n--- agent__doc-validator Logs ---\n{validator_logs}\n--------------------------------")
    if "Markdown Documentation Validator" in validator_logs and "Dynamically generated doc index at" in validator_logs:
        log_success("agent__doc-validator log verification passed (docs validator compiled index)")
    else:
        log_failure("agent__doc-validator logs do not contain index compilation confirmations")

    # Check if host file index.md was created and populated
    if host_index.exists():
        with open(host_index, 'r') as f:
            index_content = f.read()
        log_info(f"Generated host index.md contents:\n{index_content}")
        if "AgentFarm Documentation Index" in index_content and "devsecops-scanner/SKILL.md" in index_content:
            log_success("Dynamic markdown index write successfully verified on the host system!")
        else:
            log_failure("Generated host index.md does not contain expected catalog records")
    else:
        log_failure("dynamic file index.md was not created on the host filesystem!")

    # 5. In-Place Rotation Test (Configuration Drift)
    log_step("Phase 4: In-Place Rotation Test (Config Drift)")
    
    # Read original config for devsecops-scanner
    config_path = ops_dir / "agents" / "devsecops-scanner" / "config.yaml"
    with open(config_path, 'r') as f:
        orig_config_text = f.read()

    # Modify CPU to 0.8 and Memory to 512M
    modified_config = orig_config_text.replace('max_cpu: "1.5"', 'max_cpu: "0.8"').replace('max_memory: "2G"', 'max_memory: "512M"')
    log_info("Applying config drift: CPU limit to 0.8, Memory limit to 512M...")
    with open(config_path, 'w') as f:
        f.write(modified_config)

    # Capture original container ID
    old_container_id = c_scanner.id

    # Run reconciler
    log_info("Running reconciler to map configuration changes...")
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)

    # Get updated container
    try:
        new_c_scanner = client.containers.get("agent__devsecops-scanner")
        new_container_id = new_c_scanner.id
        
        if old_container_id != new_container_id:
            log_success("In-Place Rotation successfully triggered (container recreated)")
        else:
            log_failure("Rotation FAILED: container ID did not change!")

        new_attrs = new_c_scanner.attrs
        new_nano_cpus = new_attrs['HostConfig']['NanoCpus']
        expected_new_nano_cpus = int(0.8 * 1_000_000_000)
        
        new_mem = new_attrs['HostConfig']['Memory']
        expected_new_mem = 512 * 1024 * 1024

        if new_nano_cpus == expected_new_nano_cpus and new_mem == expected_new_mem:
            log_success(f"Rotated container resource boundaries validated: CPU={new_nano_cpus} nano_cpus, Memory={new_mem} bytes")
        else:
            log_failure(f"Rotated boundaries incorrect: CPU={new_nano_cpus} (exp {expected_new_nano_cpus}), Memory={new_mem} (exp {expected_new_mem})")

    except Exception as e:
        log_failure(f"Error during rotation verification: {e}")
    finally:
        # Restore original config
        log_info("Restoring original config.yaml...")
        with open(config_path, 'w') as f:
            f.write(orig_config_text)

    # 6. Orphaned Container Deletion Test
    log_step("Phase 5: Orphaned Container Deletion Test")
    
    # Rename doc-validator directory to hide it from state evaluation
    docs_dir = ops_dir / "agents" / "doc-validator"
    disabled_docs_dir = ops_dir / "agents" / "doc-validator-disabled"
    
    log_info("Hiding doc-validator configuration folder to simulate deletion...")
    shutil.move(str(docs_dir), str(disabled_docs_dir))

    try:
        # Run reconciler
        log_info("Running reconciler...")
        result = subprocess.run(cmd, capture_output=True, text=True)
        print(result.stdout)

        # Check if container is removed
        try:
            client.containers.get("agent__doc-validator")
            log_failure("Orphaned container 'agent__doc-validator' still exists after reconciliation!")
        except docker.errors.NotFound:
            log_success("Orphaned container 'agent__doc-validator' was stopped and removed successfully")

    finally:
        # Restore directory
        log_info("Restoring doc-validator configuration folder...")
        shutil.move(str(disabled_docs_dir), str(docs_dir))

    # Run reconciler one final time to restore state
    log_step("Phase 6: Finalizing & Restoring Cluster State")
    subprocess.run(cmd, capture_output=True)
    
    try:
        client.containers.get("agent__doc-validator")
        log_success("Cluster state fully restored")
    except docker.errors.NotFound:
        log_failure("Failed to restore doc-validator on final reconciliation")

    log_step("All E2E Developer Demo Verification Tests Completed Successfully!")
    log_success("AgentFarm GitOps, dynamic mounts & security isolation boundaries are fully verified.")

if __name__ == "__main__":
    main()
