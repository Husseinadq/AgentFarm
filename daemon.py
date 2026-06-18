#!/usr/bin/env python3
import os
import sys
import time
import yaml
import docker
import argparse
import logging
from pathlib import Path

# Setup logging with vibrant, readable format
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger("AgentFarmDaemon")

class AgentFarmReconciler:
    def __init__(self, ops_dir, debug_mode=False):
        self.ops_dir = Path(ops_dir).resolve()
        self.debug_mode = debug_mode
        self.client = docker.from_env()
        logger.info(f"Initialized Docker client. API Version: {self.client.version().get('ApiVersion')}")

    def parse_memory(self, mem_str):
        """Parse memory string (e.g. 2G, 512M) to bytes and return it as integer or docker units."""
        if not mem_str:
            return None
        mem_str = str(mem_str).strip().upper()
        # Docker client can accept strings like "2g", "512m", etc.
        # But for comparison we need to normalize to bytes.
        units = {'K': 1024, 'M': 1024**2, 'G': 1024**3, 'T': 1024**4}
        if mem_str[-1] in units:
            try:
                val = float(mem_str[:-1])
                return int(val * units[mem_str[-1]])
            except ValueError:
                pass
        try:
            return int(mem_str)
        except ValueError:
            return None

    def parse_cpu(self, cpu_str):
        """Parse CPU string (e.g. 1.5) to nano_cpus."""
        if not cpu_str:
            return None
        try:
            return int(float(cpu_str) * 1_000_000_000)
        except ValueError:
            return None

    def get_image_tag_from_engine(self, engine_str):
        """Convert 'openclaw-core:v1.2.0' to 'agentfarm-node:v1.2.0'."""
        if ':' in engine_str:
            parts = engine_str.split(':')
            version = parts[-1]
            return f"agentfarm-node:{version}"
        return "agentfarm-node:latest"

    def evaluate_target_state(self):
        """Phase 1: Parse agent subfolders and build target state graph."""
        agents_dir = self.ops_dir / "agents"
        if not agents_dir.exists() or not agents_dir.is_dir():
            logger.warning(f"Agents directory {agents_dir} not found!")
            return {}

        target_state = {}
        for agent_path in agents_dir.iterdir():
            if not agent_path.is_dir():
                continue
            
            config_file = agent_path / "config.yaml"
            if not config_file.exists():
                logger.warning(f"Missing config.yaml in agent folder {agent_path.name}. Skipping.")
                continue

            try:
                with open(config_file, 'r') as f:
                    config = yaml.safe_load(f)
            except Exception as e:
                logger.error(f"Failed to parse {config_file}: {e}. Skipping.")
                continue

            # Validate name matching directory
            agent_name = config.get("agent_name")
            if not agent_name:
                logger.warning(f"No 'agent_name' specified in config.yaml for agent folder {agent_path.name}. Skipping.")
                continue

            if agent_name != agent_path.name:
                logger.warning(f"Agent name '{agent_name}' in config.yaml does not match folder name '{agent_path.name}'. Overriding to folder name.")
                agent_name = agent_path.name
                config["agent_name"] = agent_name

            # Build volumes target
            target_volumes = {}
            # Always mount the agent's folder to /app inside the container
            target_volumes[str(agent_path.resolve())] = {'bind': '/app', 'mode': 'rw'}
            
            # Additional volumes from config
            volumes_list = config.get("volumes", []) or []
            for vol in volumes_list:
                h_path = vol.get("host_path")
                c_path = vol.get("container_path")
                mode = vol.get("mode", "ro")
                if h_path and c_path:
                    # Resolve host path to absolute path
                    abs_h_path = str(Path(h_path).resolve())
                    target_volumes[abs_h_path] = {'bind': c_path, 'mode': mode}

            config["parsed_volumes"] = target_volumes
            target_state[agent_name] = config

        return target_state

    def compare_mounts(self, running_binds, target_volumes):
        """Compare running container binds with target volumes."""
        # running_binds is list: ['/host/path:/container/path:ro', ...]
        running_dict = {}
        if running_binds:
            for bind in running_binds:
                parts = bind.split(':')
                if len(parts) >= 2:
                    h_path = parts[0]
                    c_path = parts[1]
                    mode = parts[2] if len(parts) > 2 else 'rw'
                    running_dict[c_path] = {'host': str(Path(h_path).resolve()), 'mode': mode}

        target_dict = {}
        for h_path, details in target_volumes.items():
            c_path = details['bind']
            mode = details.get('mode', 'rw')
            target_dict[c_path] = {'host': str(Path(h_path).resolve()), 'mode': mode}

        if len(running_dict) != len(target_dict):
            return False

        for c_path, details in target_dict.items():
            if c_path not in running_dict:
                return False
            r_details = running_dict[c_path]
            # Check host paths are equivalent
            if r_details['host'] != details['host']:
                return False
            if r_details['mode'] != details['mode']:
                return False

        return True

    def compare_env(self, running_env, target_env):
        """Compare running container environment list with target dict."""
        # running_env is list: ['KEY=VAL', ...]
        running_dict = {}
        if running_env:
            for item in running_env:
                if '=' in item:
                    k, v = item.split('=', 1)
                    running_dict[k] = v

        for k, v in target_env.items():
            if running_dict.get(k) != str(v):
                return False
        return True

    def check_image_exists_or_build(self, tag):
        """Check if image exists, otherwise trigger a build."""
        try:
            self.client.images.get(tag)
            logger.info(f"Docker image '{tag}' found in local cache.")
        except docker.errors.ImageNotFound:
            logger.info(f"Docker image '{tag}' not found. Starting compilation sandbox build...")
            workspace_dir = Path(__file__).parent.resolve()
            # Verify Dockerfile exists
            dockerfile = workspace_dir / "Dockerfile"
            if not dockerfile.exists():
                raise FileNotFoundError(f"Dockerfile not found at {dockerfile} to build {tag}!")
            
            logger.info(f"Building image '{tag}' using build context: '{workspace_dir}'")
            import subprocess
            cmd = ["docker", "build", "-t", tag, "-f", str(dockerfile), str(workspace_dir)]
            # Set BuildKit environment variable
            env = os.environ.copy()
            env["DOCKER_BUILDKIT"] = "1"
            
            result = subprocess.run(cmd, env=env, capture_output=True, text=True)
            if result.returncode != 0:
                logger.error(f"Docker build failed:\nStdout:\n{result.stdout}\nStderr:\n{result.stderr}")
                raise RuntimeError(f"Docker build failed with code {result.returncode}")
            logger.info(f"Successfully compiled and tagged image '{tag}'.")

    def create_agent_container(self, agent_name, config):
        """Phase 3: Defensive Isolation - Creation Cycle."""
        logger.info(f"[{agent_name}] Launching creation cycle...")
        
        # Get target image tag
        engine_str = config.get("engine", "openclaw-core:v1.2.0")
        image_tag = self.get_image_tag_from_engine(engine_str)
        self.check_image_exists_or_build(image_tag)

        # Parse resource constraints
        res = config.get("resources", {})
        max_cpu = res.get("max_cpu")
        max_memory = res.get("max_memory")
        
        nano_cpus = self.parse_cpu(max_cpu)
        mem_bytes = self.parse_memory(max_memory)

        # Environment
        provider = config.get("provider", "unknown-provider")
        env_vars = {
            "AGENT_MODELS_PROVIDER": provider,
            "AGENT_CONFIG_SKILL_PATH": "/app/SKILL.md",
            "AGENTFARM_DEBUG_MODE": "true" if self.debug_mode else "false"
        }

        # Volumes mapping
        volumes = config.get("parsed_volumes", {})

        # Ensure all host directories exist
        for host_path in volumes.keys():
            Path(host_path).mkdir(parents=True, exist_ok=True)

        container_name = f"agent__{agent_name}"
        logger.info(f"[{agent_name}] Starting container '{container_name}' with limits: CPU={max_cpu} ({nano_cpus} nano_cpus), Memory={max_memory} ({mem_bytes} bytes)")
        
        try:
            container = self.client.containers.run(
                image=image_tag,
                name=container_name,
                detach=True,
                nano_cpus=nano_cpus,
                mem_limit=mem_bytes,
                volumes=volumes,
                environment=env_vars,
                restart_policy={"Name": "on-failure", "MaximumRetryCount": 5}
            )
            logger.info(f"[{agent_name}] Container started successfully. ID: {container.short_id}")
            return container
        except Exception as e:
            logger.error(f"[{agent_name}] Failed to start container: {e}")
            raise e

    def reconcile(self):
        """Execute Phase 1, Phase 2, Phase 3 reconciliation."""
        logger.info("-------------------- Reconciliation Loop Starting --------------------")
        
        # Phase 1: State Evaluation
        target_state = self.evaluate_target_state()
        logger.info(f"Declared target state contains {len(target_state)} agents: {list(target_state.keys())}")

        # Phase 2: Diff Mapping (Retrieve active containers)
        active_containers = {}
        for c in self.client.containers.list(all=True):
            if c.name.startswith("agent__"):
                agent_name = c.name[len("agent__"):]
                active_containers[agent_name] = c

        logger.info(f"Active infrastructure contains {len(active_containers)} containers: {list(active_containers.keys())}")

        # Determine changes
        to_create = []
        to_delete = []
        to_rotate = []

        # Check targets
        for name, config in target_state.items():
            if name not in active_containers:
                to_create.append(name)
            else:
                container = active_containers[name]
                # Check running state
                if container.status != "running":
                    logger.warning(f"[{name}] Container exists but is in status '{container.status}'. Requiring rotation/restart.")
                    to_rotate.append((name, "status_not_running"))
                    continue

                # Inspect configuration
                try:
                    c_attrs = container.attrs
                    
                    # 1. Image
                    engine_str = config.get("engine", "openclaw-core:v1.2.0")
                    target_image = self.get_image_tag_from_engine(engine_str)
                    running_image = c_attrs['Config']['Image']
                    # Docker can return image digest/id if matched, let's normalize check or tag checks
                    # Compare running image name or tags.
                    # A robust way is checking tags
                    image_obj = self.client.images.get(running_image)
                    if target_image not in image_obj.tags:
                        logger.info(f"[{name}] Engine version mismatch. Target: {target_image}, Running tags: {image_obj.tags}")
                        to_rotate.append((name, "engine_mismatch"))
                        continue

                    # 2. Resources (CPU Limits)
                    res = config.get("resources", {})
                    target_nano_cpus = self.parse_cpu(res.get("max_cpu"))
                    running_nano_cpus = c_attrs['HostConfig'].get('NanoCpus')
                    if target_nano_cpus != running_nano_cpus:
                        logger.info(f"[{name}] CPU Limit mismatch. Target: {target_nano_cpus}, Running: {running_nano_cpus}")
                        to_rotate.append((name, "cpu_limit_mismatch"))
                        continue

                    # 3. Resources (Memory Limits)
                    target_mem = self.parse_memory(res.get("max_memory"))
                    running_mem = c_attrs['HostConfig'].get('Memory')
                    if target_mem != running_mem:
                        logger.info(f"[{name}] Memory Limit mismatch. Target: {target_mem}, Running: {running_mem}")
                        to_rotate.append((name, "mem_limit_mismatch"))
                        continue

                    # 4. Volumes mapping
                    target_vols = config.get("parsed_volumes", {})
                    running_binds = c_attrs['HostConfig'].get('Binds')
                    if not self.compare_mounts(running_binds, target_vols):
                        logger.info(f"[{name}] Volume mounts mismatch. Target binds: {target_vols}, Running: {running_binds}")
                        to_rotate.append((name, "volumes_mismatch"))
                        continue

                    # 5. Environment
                    provider = config.get("provider", "unknown-provider")
                    target_env = {
                        "AGENT_MODELS_PROVIDER": provider,
                        "AGENT_CONFIG_SKILL_PATH": "/app/SKILL.md"
                    }
                    running_env = c_attrs['Config'].get('Env')
                    if not self.compare_env(running_env, target_env):
                        logger.info(f"[{name}] Environment variables mismatch.")
                        to_rotate.append((name, "env_mismatch"))
                        continue

                except Exception as e:
                    logger.error(f"[{name}] Error inspecting container: {e}. Rotating for safety.")
                    to_rotate.append((name, f"inspect_error: {e}"))

        # Check orphaned containers (Deletions)
        for name, container in active_containers.items():
            if name not in target_state:
                to_delete.append(name)

        # Phase 3 execution: Deletion first, then Rotation, then Creation
        # 1. Handle Deletions
        for name in to_delete:
            container = active_containers[name]
            logger.info(f"[{name}] Declared target missing. Deleting container 'agent__{name}'...")
            try:
                container.stop(timeout=5)
                container.remove()
                logger.info(f"[{name}] Container removed successfully.")
            except Exception as e:
                logger.error(f"[{name}] Failed to delete container: {e}")

        # 2. Handle Rotations
        for name, reason in to_rotate:
            container = active_containers[name]
            logger.info(f"[{name}] In-Place Rotation triggered due to: '{reason}'. Recreating container...")
            try:
                logger.info(f"[{name}] Stopping container...")
                container.stop(timeout=5)
                logger.info(f"[{name}] Removing container...")
                container.remove()
                
                # Recreate
                self.create_agent_container(name, target_state[name])
                logger.info(f"[{name}] Rotation complete.")
            except Exception as e:
                logger.error(f"[{name}] Failed rotating container: {e}")

        # 3. Handle Creations
        for name in to_create:
            try:
                self.create_agent_container(name, target_state[name])
            except Exception as e:
                logger.error(f"[{name}] Failed to create container: {e}")

        logger.info("-------------------- Reconciliation Loop Finished --------------------\n")


def main():
    parser = argparse.ArgumentParser(description="AgentFarm Master GitOps Reconciliation Daemon")
    parser.add_argument("--ops-dir", default="./agent-farm-ops", help="Path to declarative configurations folder")
    parser.add_argument("--interval", type=int, default=10, help="Polling interval in seconds")
    parser.add_argument("--once", action="store_true", help="Execute reconciliation loop once and exit")
    parser.add_argument("--debug", action="store_true", help="Enable AgentFarm Debug Mode (scaling heartbeat speeds)")
    args = parser.parse_args()

    reconciler = AgentFarmReconciler(args.ops_dir, debug_mode=args.debug)

    if args.once:
        reconciler.reconcile()
    else:
        logger.info(f"Starting continuous AgentFarm daemon loop. Interval: {args.interval}s. Debug: {args.debug}")
        try:
            while True:
                reconciler.reconcile()
                time.sleep(args.interval)
        except KeyboardInterrupt:
            logger.info("Daemon shutdown requested by operator. Exiting.")

if __name__ == "__main__":
    main()
