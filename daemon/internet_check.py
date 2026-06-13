import socket
import time

from state import int_state
status = True
def check_internet(host="8.8.8.8", port=53, timeout=3):

    while(True):
        time.sleep(2)

        try:
            socket.setdefaulttimeout(timeout)
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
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
    


