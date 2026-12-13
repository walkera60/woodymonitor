# Supported hardware and controller connection

## Verified reference installation

The reference build inspected for this release runs on a Raspberry Pi 3 Model B Plus
with Debian 13 (64 bit) and an FTDI Chipi-X USB serial adapter. The adapter appears
as a stable `/dev/serial/by-id/` device and is used at 9600 baud, 8 data bits, no
parity, 1 stop bit, with hardware/software flow control disabled.

This confirms the host hardware and serial settings of the inspected installation.
It does not certify every NBE, Scotte, Woody, controller revision, or cable pinout.
Check the manual for the exact controller before connecting.

## Safe connection principles

- Use the controller's documented PC/serial interface and a compatible USB-to-serial
  adapter with the electrical levels required by that interface.
- Connect only the documented GND, TX and RX signals; TX and RX are crossed between
  the two endpoints.
- Do not connect the controller serial signals to Raspberry Pi GPIO pins.
- Do not assume a connector pin order from another controller model.
- Power down as directed by the controller manual before wiring.
- The software communicates using the controller's normal serial protocol. This
  repository does not include or modify burner-controller firmware.

The NBE Scotte v6.01 manual's PC-interface description is a useful reference for
that specific generation: https://www.nbe.dk/wp-content/uploads/2015/08/scotte-version-6.01.pdf#page=17
FTDI cable/interface data: https://ftdichip.com/document/cable-data-sheets/

## Serial setup

After connecting the adapter, find its persistent name:

```sh
ls -l /dev/serial/by-id/
```

Set `WOODY_SERIAL_DEVICE` in the private `.env` file to that path. The installer
adds the service account to available `dialout` and `plugdev` groups. Log out and
back in after installation if shell access needs the new groups. The service uses
the groups directly through systemd.

The active reference controller model and firmware revision were not available for
independent verification. Confirm compatibility against your exact controller
manual before enabling burner control.
