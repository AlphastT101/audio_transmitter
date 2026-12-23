from collections import deque
import select
import socket
import time

import pyaudio

import utils

AUDIO_PORT = 9678
DISCOVERY_PORT = 9679
CHUNK_FRAMES = 480
JITTER_BUFFER_BLOCKS = 6
JITTER_PREFILL_BLOCKS = 2
STREAM_FORMAT = pyaudio.paInt16


def run_socket_connection(port, audio_stream, sample_rate, channels):
    expected_packet_size = CHUNK_FRAMES * channels * 2
    silence_frame = bytes(expected_packet_size)
    silence_interval = CHUNK_FRAMES / sample_rate
    discovery_response = utils.make_discovery_response(
        sample_rate, channels, port
    )

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as audio_socket:
        audio_socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)
        audio_socket.bind(("", int(port)))

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as discovery_socket:
            discovery_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            discovery_socket.bind(("", DISCOVERY_PORT))

            print()
            ip = utils.get_lan_ip(socket)
            print(f"Your LAN IP (optional): \033[95m{ip}\033[0m")
            print(f"Audio port: \033[95m{port}\033[0m")
            print("Waiting for transmitter discovery...")
            print()

            malformed_packet_reported = False
            transmitter_discovered = False
            audio_source = None
            audio_buffer = deque()
            playback_started = False
            next_output_time = time.monotonic() + silence_interval
            while True:
                timeout = max(0, next_output_time - time.monotonic())
                readable, _, _ = select.select(
                    [audio_socket, discovery_socket], [], [], timeout
                )
                for ready_socket in readable:
                    if ready_socket is discovery_socket:
                        request, address = discovery_socket.recvfrom(1024)
                        if request == utils.DISCOVERY_REQUEST:
                            if not transmitter_discovered:
                                print(
                                    "Transmitter discovered; waiting for audio..."
                                )
                                transmitter_discovered = True
                            discovery_socket.sendto(discovery_response, address)
                        continue

                    while select.select([audio_socket], [], [], 0)[0]:
                        data, address = audio_socket.recvfrom(4096)
                        if len(data) != expected_packet_size:
                            if not malformed_packet_reported:
                                print(
                                    "Ignoring an audio packet with an unexpected size."
                                )
                                malformed_packet_reported = True
                            continue
                        if audio_source != address[0]:
                            if audio_source is None:
                                print(f"Audio stream started from {address[0]}.")
                            else:
                                print(f"Audio source changed to {address[0]}.")
                            audio_source = address[0]
                        if len(audio_buffer) >= JITTER_BUFFER_BLOCKS:
                            audio_buffer.popleft()
                        audio_buffer.append(data)

                now = time.monotonic()
                if now < next_output_time:
                    continue

                if playback_started and audio_buffer:
                    output_data = audio_buffer.popleft()
                elif len(audio_buffer) >= JITTER_PREFILL_BLOCKS:
                    playback_started = True
                    output_data = audio_buffer.popleft()
                else:
                    playback_started = False
                    output_data = silence_frame

                next_output_time += silence_interval
                audio_stream.write(output_data, exception_on_underflow=False)
                now = time.monotonic()
                if next_output_time < now:
                    next_output_time = now


def main():
    audio = pyaudio.PyAudio()
    stream = None
    try:
        output_devices = utils.get_output_devices(audio)
        if not output_devices:
            print("No output device found.")
            return

        selected_device_id = utils.handle_device_selection(None, output_devices)
        selected_device_info = output_devices[selected_device_id]
        channels = min(2, int(selected_device_info["maxOutputChannels"]))
        sample_rate = int(round(selected_device_info["defaultSampleRate"]))

        stream = audio.open(
            format=STREAM_FORMAT,
            channels=channels,
            rate=sample_rate,
            output=True,
            frames_per_buffer=CHUNK_FRAMES,
            output_device_index=selected_device_id,
        )
        print(
            "PortAudio-reported output latency: "
            f"{stream.get_output_latency() * 1000:.0f} ms"
        )

        run_socket_connection(AUDIO_PORT, stream, sample_rate, channels)
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        if stream is not None:
            stream.close()
        audio.terminate()


if __name__ == "__main__":
    main()
