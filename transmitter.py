import socket
import threading
import time

import sounddevice as sd

import utils

AUDIO_PORT = 9678
DISCOVERY_PORT = 9679
DISCOVERY_INTERVAL = 1.0
CHUNK_FRAMES = 480


def audio_callback(indata, frames, time_info, status, state):
    if status:
        print(f"Audio input status: {status}")

    with state["lock"]:
        destination = state["destination"]

    if destination is not None:
        try:
            state["audio_socket"].sendto(indata.tobytes(), destination)
        except OSError as error:
            print(f"Audio send error: {error}")


def discover_receiver(state, manual_ip, stop_event, found_event):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as discovery_socket:
        discovery_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        discovery_socket.settimeout(0.25)

        while not stop_event.is_set():
            targets = [("255.255.255.255", DISCOVERY_PORT)]
            if manual_ip:
                targets.append((manual_ip, DISCOVERY_PORT))
            for target in targets:
                try:
                    discovery_socket.sendto(utils.DISCOVERY_REQUEST, target)
                except OSError as error:
                    print(f"Discovery send error to {target[0]}: {error}")

            deadline = time.monotonic() + DISCOVERY_INTERVAL
            while not stop_event.is_set() and time.monotonic() < deadline:
                try:
                    response, address = discovery_socket.recvfrom(1024)
                except socket.timeout:
                    continue
                except OSError as error:
                    if not stop_event.is_set():
                        # Windows surfaces unreachable UDP broadcasts as WSAECONNRESET.
                        if getattr(error, "winerror", None) == 10054:
                            continue
                        print(f"Discovery receive error: {error}")
                    break

                config = utils.parse_discovery_response(response)
                if config is None:
                    continue

                sample_rate, channels, audio_port = config
                destination = (address[0], audio_port)
                with state["lock"]:
                    if state["audio_config"] is None:
                        state["audio_config"] = (sample_rate, channels)
                    changed = state["destination"] != destination
                    state["destination"] = destination
                if changed:
                    print(f"Receiver found at {destination[0]}:{audio_port}")
                found_event.set()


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
