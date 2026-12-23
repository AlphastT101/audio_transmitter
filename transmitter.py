import array
import select
import socket
import threading
import time

import sounddevice as sd

import utils

AUDIO_PORT = 9678
DISCOVERY_PORT = 9679
DISCOVERY_INTERVAL = 1.0
CHUNK_FRAMES = 480
SILENCE_PEAK_THRESHOLD = 64
SILENCE_BLOCKS_BEFORE_SUPPRESSION = 5


def is_silent(audio_data):
    samples = array.array("h")
    samples.frombytes(audio_data)
    peak = max((abs(sample) for sample in samples), default=0)
    return peak <= SILENCE_PEAK_THRESHOLD


def create_discovery_sockets():
    broadcast_sockets = []
    local_addresses = utils.get_local_ipv4_addresses()

    for local_address in local_addresses:
        discovery_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            discovery_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            discovery_socket.bind((local_address, 0))
            broadcast_sockets.append(discovery_socket)
        except OSError as error:
            discovery_socket.close()
            print(f"Could not search on interface {local_address}: {error}")

    if not broadcast_sockets:
        discovery_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        discovery_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        broadcast_sockets.append(discovery_socket)
        print("No individual interfaces found; using the default network route.")

    unicast_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    for discovery_socket in broadcast_sockets + [unicast_socket]:
        discovery_socket.setblocking(False)

    return broadcast_sockets, unicast_socket


def audio_callback(indata, frames, time_info, status, state):
    if status:
        print(f"Audio input status: {status}")

    audio_data = indata.tobytes()
    if is_silent(audio_data):
        state["quiet_blocks"] += 1
        if state["quiet_blocks"] >= SILENCE_BLOCKS_BEFORE_SUPPRESSION:
            return
    else:
        state["quiet_blocks"] = 0

    with state["lock"]:
        destination = state["destination"]

    if destination is not None:
        try:
            state["audio_socket"].sendto(audio_data, destination)
        except OSError as error:
            print(f"Audio send error: {error}")


def discover_receiver(state, manual_ip, stop_event, found_event):
    broadcast_sockets, unicast_socket = create_discovery_sockets()
    discovery_sockets = broadcast_sockets + [unicast_socket]
    responder_last_seen = {}
    responder_configs = {}
    try:
        while not stop_event.is_set():
            for discovery_socket in broadcast_sockets:
                try:
                    discovery_socket.sendto(
                        utils.DISCOVERY_REQUEST,
                        ("255.255.255.255", DISCOVERY_PORT),
                    )
                except OSError as error:
                    print(f"Discovery send error: {error}")

            unicast_targets = set()
            if manual_ip:
                unicast_targets.add(manual_ip)
            with state["lock"]:
                if state["destination"] is not None:
                    unicast_targets.add(state["destination"][0])
            for target_ip in unicast_targets:
                try:
                    unicast_socket.sendto(
                        utils.DISCOVERY_REQUEST, (target_ip, DISCOVERY_PORT)
                    )
                except OSError as error:
                    print(f"Discovery send error to {target_ip}: {error}")

            deadline = time.monotonic() + DISCOVERY_INTERVAL
            while not stop_event.is_set() and time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                try:
                    readable, _, _ = select.select(
                        discovery_sockets, [], [], min(0.25, remaining)
                    )
                except OSError as error:
                    print(f"Discovery wait error: {error}")
                    break
                if not readable:
                    continue

                for discovery_socket in readable:
                    try:
                        response, address = discovery_socket.recvfrom(1024)
                    except OSError as error:
                        # Windows surfaces unreachable UDP broadcasts as WSAECONNRESET.
                        if getattr(error, "winerror", None) == 10054:
                            continue
                        if not stop_event.is_set():
                            print(f"Discovery receive error: {error}")
                        continue

                    config = utils.parse_discovery_response(response)
                    if config is None:
                        continue

                    sample_rate, channels, audio_port = config
                    destination = (address[0], audio_port)
                    now = time.monotonic()
                    responder_last_seen[destination] = now
                    responder_configs[destination] = (sample_rate, channels)

                    with state["lock"]:
                        current_destination = state["destination"]
                        current_seen = responder_last_seen.get(current_destination, 0)
                        if (
                            current_destination is None
                            or now - current_seen > DISCOVERY_INTERVAL * 3
                        ):
                            destination = max(
                                responder_last_seen,
                                key=responder_last_seen.get,
                            )
                            state["destination"] = destination
                            if state["audio_config"] is None:
                                state["audio_config"] = responder_configs[destination]
                            print(
                                f"Receiver found at {destination[0]}:{destination[1]}"
                            )
                    found_event.set()
    finally:
        for discovery_socket in discovery_sockets:
            discovery_socket.close()


def select_input_device():
    devices = sd.query_devices()
    print(f"\033[36mAvailable devices:\n{devices}\033[0m")

    stereo_device = next(
        (index for index, device in enumerate(devices) if "Stereo" in device["name"]),
        None,
    )
    if stereo_device is not None:
        selection = input(
            "\033[34mPress Enter to use the detected stereo device, "
            "or enter a device number: \033[0m"
        ).strip()
        return int(selection) if selection else stereo_device

    print("No stereo device detected. Select a capture device manually.")
    return int(input("Enter the device number: "))


def main():
    selected_device = select_input_device()
    entered_ip = input(
        "Receiver IP (optional; press Enter for automatic discovery): "
    ).strip()
    try:
        manual_ip = socket.gethostbyname(entered_ip) if entered_ip else None
    except OSError as error:
        print(f"Invalid receiver address: {error}")
        return

    state = {
        "audio_socket": socket.socket(socket.AF_INET, socket.SOCK_DGRAM),
        "audio_config": None,
        "destination": None,
        "lock": threading.Lock(),
        "quiet_blocks": 0,
    }
    stop_event = threading.Event()
    found_event = threading.Event()
    discovery_thread = threading.Thread(
        target=discover_receiver,
        args=(state, manual_ip, stop_event, found_event),
        daemon=True,
    )

    print("Searching for the receiver...")
    discovery_thread.start()
    try:
        while not found_event.wait(0.25):
            pass

        with state["lock"]:
            sample_rate, channels = state["audio_config"]
        print(
            f"Streaming {sample_rate} Hz, {channels}-channel audio "
            f"in {CHUNK_FRAMES}-frame packets."
        )

        with sd.InputStream(
            callback=lambda indata, frames, time_info, status: audio_callback(
                indata, frames, time_info, status, state
            ),
            channels=channels,
            samplerate=sample_rate,
            latency="low",
            dtype="int16",
            blocksize=CHUNK_FRAMES,
            device=selected_device,
        ):
            input("Press Enter to stop streaming...")
    except KeyboardInterrupt:
        print("\nStopping audio stream.")
    except Exception as error:
        print(f"Audio streaming error: {error}")
    finally:
        stop_event.set()
        discovery_thread.join(timeout=1.5)
        state["audio_socket"].close()


if __name__ == "__main__":
    main()
