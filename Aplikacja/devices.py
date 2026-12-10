"""Urządzenia wyświetlane w lokalnym laboratorium Eco-Wind."""

# Stały, nieregularny wybór numerów utrzymuje tożsamość urządzeń między uruchomieniami.
TURBINE_NUMBERS = (1, 4, 9, 13, 18, 24, 33, 40)
TURBINES = {f'wt_{number:02d}_node': f'Turbina WT-{number:02d}' for number in TURBINE_NUMBERS}
STATION = 'substation_gw'
DEVICE_ORDER = (STATION, *TURBINES)
DEVICES = {**TURBINES, STATION: 'Stacja transformatorowa'}


def device_sort_key(device_id):
    try:
        return (0, DEVICE_ORDER.index(device_id), '')
    except ValueError:
        return (1, 0, str(device_id))
