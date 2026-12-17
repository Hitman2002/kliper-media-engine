import sys
from guest import qmp
print(qmp("human-monitor-command", **{"command-line": sys.argv[1]}).strip())
