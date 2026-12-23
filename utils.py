import ipaddress
import socket
import subprocess
import sys


DISCOVERY_REQUEST = b"AUDIO_TRANSMITTER_DISCOVER_V1"
DISCOVERY_RESPONSE_PREFIX = "AUDIO_RECEIVER_V1"


def get_local_ipv4_addresses():
    addresses = set()

    if sys.platform == "win32":
        try:
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Get-NetIPConfiguration | "
                    "Where-Object { $_.NetAdapter.Status -eq 'Up' } | "
                    "ForEach-Object { $_.IPv4Address.IPAddress }",
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            )
            candidates = result.stdout.splitlines()
        except (OSError, subprocess.SubprocessError) as error:
            print(f"Could not enumerate Windows network interfaces: {error}")
            candidates = []

        for candidate in candidates:
            try:
                address = ipaddress.ip_address(candidate.strip())
            except ValueError:
                continue
            if address.version == 4 and not address.is_loopback:
                addresses.add(str(address))

    if not addresses:
        try:
            records = socket.getaddrinfo(
                socket.gethostname(), None, socket.AF_INET, socket.SOCK_DGRAM
            )
            for record in records:
                address = ipaddress.ip_address(record[4][0])
                if not address.is_loopback and not address.is_unspecified:
                    addresses.add(str(address))
        except (OSError, ValueError) as error:
            print(f"Could not enumerate local IPv4 addresses: {error}")

    return sorted(addresses)


def make_discovery_response(sample_rate, channels, audio_port):
    return (
        f"{DISCOVERY_RESPONSE_PREFIX}|{sample_rate}|{channels}|{audio_port}"
    ).encode("ascii")


def parse_discovery_response(data):
    try:
        prefix, sample_rate, channels, audio_port = data.decode("ascii").split("|")
        sample_rate = int(sample_rate)
        channels = int(channels)
        audio_port = int(audio_port)
    except (UnicodeDecodeError, ValueError):
        return None

    if (
        prefix != DISCOVERY_RESPONSE_PREFIX
        or sample_rate <= 0
        or channels not in (1, 2)
        or not 1 <= audio_port <= 65535
    ):
        return None
    return sample_rate, channels, audio_port


def get_wasapi_devices(pyaudio):
    """
    Get available WASAPI devices.
    :param pyaudio: PyAudio object
    :return: a dictionary containing the device ID mapped with the device
             information
    """
    device_id = -1
    wasapi_devices = dict()
    while True:
        device_id += 1
        try:
            device_info = pyaudio.get_device_info_by_index(device_id)
            api_info = pyaudio.get_host_api_info_by_index(device_info["hostApi"])
            is_wasapi = api_info["name"].find("WASAPI") != -1
            if is_wasapi:
                wasapi_devices[device_id] = device_info
        except IOError:
            # device_id not found
            break

    return wasapi_devices


def get_output_devices(pyaudio):
    """
    Get available output devices.
    :param pyaudio: PyAudio object
    :return: a dictionary containing the device ID mapped with the device
             information
    """
    device_id = -1
    output_devices = dict()
    while True:
        device_id += 1
        try:
            device_info = pyaudio.get_device_info_by_index(device_id)
            is_output = device_info["maxOutputChannels"] > 0
            if is_output:
                output_devices[device_id] = device_info
        except IOError:
            # device_id not found
            break

    return output_devices


def print_device_dict(device_dict):
    """
    Print the given device dictionary in a user friendly way.
    :param device_dict: a dictionary containing the device ID mapped with the
                        device information
    """
    for device_id in device_dict:
        print(str(device_id) + ':', device_dict[device_id]['name'])


def handle_device_selection(selected_device_id_str, valid_devices):
    """
    Checks whether a device selection is valid based on a dictionary of valid
    devices or prompts the user for a new selection otherwise.
    :param selected_device_id_str: the selected device ID (string or None)
    :param valid_devices: valid devices in a dictionary containing the device
                          ID mapped with the device information
    :return: the final device ID selection, which is guaranteed to be valid
             (integer)
    """
    if not valid_devices:
        raise ValueError("No output devices are available for selection.")

    if selected_device_id_str is not None:
        try:
            selected_device_id = int(selected_device_id_str)
        except ValueError:
            print(f"Invalid device ID given ({selected_device_id_str}).")
        else:
            if selected_device_id in valid_devices:
                return selected_device_id
            print(f"Invalid device ID given ({selected_device_id}).")

    default_device_id = next(iter(valid_devices))
    print('\033[36mAvailable devices:')
    print_device_dict(valid_devices)
    print()
    while True:
        selection = input(
            "Choose a device as a speaker, or press Enter to use "
            f"{default_device_id}: \033[0m"
        ).strip()
        if not selection:
            return default_device_id

        try:
            selected_device_id = int(selection)
        except ValueError:
            print("Please enter a device number or press Enter for the default.")
            continue

        if selected_device_id in valid_devices:
            return selected_device_id
        print(f"Invalid device ID ({selected_device_id}), please try again.")

def get_lan_ip(socket):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except OSError as e:
            return f"Unavailable ({e})"