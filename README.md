# Audio transmitter

Stream PC audio to another device, such as an Android phone. The PC runs
`transmitter.py`; the phone runs `receiver.py`.

## Setup

On the PC, install the capture and audio dependencies:

```bash
pip install -r requirements.txt
```

On Android, install Termux and its PortAudio prerequisites first:

```bash
pkg update
pkg install python clang libffi portaudio git
```

Then install the phone's playback dependency:

```bash
pip install pyaudio
```

Start the receiver on the phone:

```bash
python receiver.py
```

Choose the phone's audio output device when prompted. Then start the
transmitter on the PC:

```bash
python transmitter.py
```

Choose the PC audio capture device. At the receiver-IP prompt, press Enter for
automatic discovery, or enter an IP to use it as an additional discovery hint.
The prompt remains available, but you do not need to enter an address.

The transmitter keeps searching from every detected PC IPv4 interface if the
receiver is not running yet, and updates the destination if the receiver's
address changes. The receiver listens on all interfaces. Both scripts must use
this version because audio is sent as low-latency UDP packets.

## Latency and network notes

Audio is sent in 10 ms chunks instead of being accumulated in a large TCP
buffer. After 50 ms of near-silence, the transmitter pauses audio packets and
the receiver fills the gap locally with silence, reducing idle Wi-Fi traffic.
The receiver uses a small bounded jitter buffer to smooth Wi-Fi packet timing.
UDP minimizes buffering delay, but a lost packet can briefly interrupt audio.
For reliable automatic discovery, allow Python through the PC firewall on the
connected network. If discovery is blocked by the network or firewall, enter
the receiver IP shown by `receiver.py`.

Bluetooth headphones can add latency independently of this program. This
change minimizes the buffering controlled by the scripts; it cannot remove
Bluetooth codec or device latency.
