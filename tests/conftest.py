import os

# EDGAR helpers refuse to build a request without SEC_USER_AGENT. Tests mock
# every HTTP call, so any non-empty value will do; no address is ever sent.
os.environ.setdefault("SEC_USER_AGENT", "FinSightAI-tests")
