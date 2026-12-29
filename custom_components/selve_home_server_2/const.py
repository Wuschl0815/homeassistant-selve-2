DOMAIN = "selve_home_server_2"

CONF_HOST = "host"
CONF_PASSWORD = "password"
CONF_NAME = "server_name"
CONF_DISABLE_POLLING = "disable_polling"


PLATFORMS: list[str] = ["cover", "binary_sensor", "switch"]

DEFAULT_UPDATE_INTERVAL = 30  # seconds
PUSH_GRACE = 45  # seconds a recent push message outweighs a failed poll
MOTION_WINDOW = 60  # seconds a movement explains end positions of other shutters
RETRY_DELAY = 3  # seconds before a failed poll is repeated once

MULTICAST_GROUP = "239.255.255.250"
MULTICAST_PORT = 1901
