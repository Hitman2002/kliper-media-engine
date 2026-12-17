import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET if sys.argv[1] != "stream" else socket.SOCK_STREAM)
s.settimeout(3)
try:
    s.connect(sys.argv[2])
    if len(sys.argv) > 3:
        try:
            s.sendall(sys.argv[3].encode())
            data = s.recv(4096)
            print(data.decode() if data else "closed-without-reply")
        except (BrokenPipeError, ConnectionResetError):
            print("closed-without-reply")
    else:
        print("connected")
except OSError as e:
    print("error", type(e).__name__)
