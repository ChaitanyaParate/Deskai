import socket
import time

from state import int_state

def check_internet(host="8.8.8.8", port=53, timeout=3):
    status = True
    while True:
        time.sleep(2)

        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect((host, port))
            finally:
                s.close()
            with int_state.lock:
                int_state.internet = True
            status = True
        except socket.error as ex:
            if status:
                print(f"Connection error: {ex}")
                status = False
            with int_state.lock:
                int_state.internet = False
    


