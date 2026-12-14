"""boto3 FALSO - responde com o mundo ficticio de demo/world.py. Usado so pela demo offline."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import world  # noqa: E402

__version__ = "fake"
_W = None


def _world():
    global _W
    if _W is None:
        _W = world.World()
    return _W


class _SM:
    def __init__(self, name):
        self.service_name = name


class _Meta:
    def __init__(self, name):
        self.service_model = _SM(name)


class _Paginator:
    def __init__(self, client, op):
        self.c, self.op = client, op

    def paginate(self, **kw):
        yield getattr(self.c, self.op)(**kw)


class FakeClient:
    def __init__(self, profile, svc, region):
        self._p, self._s, self._r = profile, svc, region
        self.meta = _Meta(svc)

    def can_paginate(self, op):
        return True

    def get_paginator(self, op):
        return _Paginator(self, op)

    def __getattr__(self, op):
        if op.startswith("_"):
            raise AttributeError(op)

        def call(**kw):
            return _world().handle(self._p, self._s, self._r, op, kw)
        return call


class Session:
    def __init__(self, profile_name=None, **kw):
        self.profile = profile_name or "default"

    def client(self, svc, region_name=None, config=None):
        return FakeClient(self.profile, svc, region_name or "us-east-1")
