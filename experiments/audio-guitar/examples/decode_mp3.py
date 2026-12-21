import argparse
import ctypes as c
import wave
from pathlib import Path


def decode(source, output, library):
    lib = c.CDLL(str(library))
    pointer = c.c_void_p
    lib.mpg123_new.argtypes = [c.c_char_p, c.POINTER(c.c_int)]
    lib.mpg123_new.restype = pointer
    lib.mpg123_open.argtypes = [pointer, c.c_char_p]
    lib.mpg123_getformat.argtypes = [
        pointer,
        c.POINTER(c.c_long),
        c.POINTER(c.c_int),
        c.POINTER(c.c_int),
    ]
    lib.mpg123_read.argtypes = [pointer, pointer, c.c_size_t, c.POINTER(c.c_size_t)]
    lib.mpg123_delete.argtypes = [pointer]
    lib.mpg123_close.argtypes = [pointer]
    if lib.mpg123_init() != 0:
        raise RuntimeError("Could not initialize mpg123")
    error = c.c_int()
    handle = lib.mpg123_new(None, c.byref(error))
    if not handle:
        raise RuntimeError(f"Could not create decoder: {error.value}")
    try:
        if lib.mpg123_open(handle, str(source).encode()) != 0:
            raise ValueError("Could not open MP3")
        rate, channels, encoding = c.c_long(), c.c_int(), c.c_int()
        if (
            lib.mpg123_getformat(
                handle, c.byref(rate), c.byref(channels), c.byref(encoding)
            )
            != 0
        ):
            raise ValueError("Could not read MP3 format")
        if encoding.value != 0xD0:  # MPG123_ENC_SIGNED_16
            raise ValueError(f"Expected signed 16-bit PCM, got {encoding.value}")
        output.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output), "wb") as wav:
            wav.setnchannels(channels.value)
            wav.setsampwidth(2)
            wav.setframerate(rate.value)
            buffer = c.create_string_buffer(65536)
            done = c.c_size_t()
            while True:
                status = lib.mpg123_read(handle, buffer, len(buffer), c.byref(done))
                if status not in (0, -12):  # MPG123_OK, MPG123_DONE
                    raise ValueError(f"MP3 decoding failed or changed format: {status}")
                wav.writeframes(buffer.raw[: done.value])
                if status == -12:
                    break
        print(f"Decoded {rate.value} Hz, {channels.value} channels to {output}")
    finally:
        lib.mpg123_close(handle)
        lib.mpg123_delete(handle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Local fallback: decode MP3 to PCM WAV using an explicitly supplied libmpg123.\n"
            "\n"
            "No library is bundled. This session used the copy already installed with Zoom.\n"
            "API reference: https://www.mpg123.org/api/group__mpg123__input.shtml\n"
        )
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--library", type=Path, required=True)
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("Output must differ from source.")
    decode(args.source, args.output, args.library)
