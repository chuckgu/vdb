"""Compile a JSON VDL declaration without opening a database."""

from vdb import DBError

from .schema import Model
from .store import Store

__all__ = ["Model", "Store", "DBError"]
