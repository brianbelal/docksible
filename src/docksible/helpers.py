import os
from re import fullmatch
from sys import path as sys_path
from secrets import token_hex
from ipaddress import ip_address


def _nginx_size(value, units):
    value = str(value)
    size = fullmatch(rf'([0-9]+)([{units}]?)', value)
    if not size:
        raise ValueError('Invalid Nginx size')
    scale = {'': 1, 'k': 1024, 'm': 1024 ** 2, 'g': 1024 ** 3}
    if int(size[1]) * scale[size[2].lower()] >= 2 ** 63:
        raise ValueError('Nginx size is too large')
    return value


def nginx_body_limit(value):
    # Nginx parses the limit as an offset, which also permits gigabytes.
    return _nginx_size(value, 'kKmMgG')


def nginx_body_buffer(value):
    return _nginx_size(value, 'kKmM')


def find_templates_dir():
    for path_str in sys_path:
        try:
            try_path = os.path.join(path_str, 'docksible', 'templates')
            assert os.path.isdir(try_path)
            return try_path
        except AssertionError:
            pass
    raise RuntimeError('Found no template directory')


def host_is_local(host):
    if host.lower() == 'localhost':
        return True
    try:
        tmp_ip = ip_address(host)
        return tmp_ip.is_loopback
    except ValueError:
        return False


def host_is_private(host):
    try:
        tmp_ip = ip_address(host)
        return tmp_ip.is_private or tmp_ip.is_link_local
    except ValueError:
        return False
