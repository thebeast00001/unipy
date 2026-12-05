"""Generated AnshPy integration aliases. Do not edit by hand."""
# ruff: noqa: F401, I001
# mypy: disable-error-code=unused-ignore
from typing import Any as _Any
from typing import Protocol as _Protocol
from typing import TYPE_CHECKING as _TYPE_CHECKING
from typing import cast as _cast
from . import capabilities as capabilities
from . import catalog as catalog
from . import ecosystem as ecosystem
from . import environment as environment
from . import lockfile as lockfile
from . import migration as migration
from . import performance as performance
from . import policy as policy
from . import plugins as plugins
from . import security_audit as security_audit

# Optional upstream packages contribute their own annotations when installed.
# Missing or untyped extras remain importable to type checkers as Any.
if _TYPE_CHECKING:
    import PIL as PIL  # type: ignore
else:
    PIL = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import aiohttp as aiohttp  # type: ignore
else:
    aiohttp = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import alembic as alembic  # type: ignore
else:
    alembic = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import anthropic as anthropic  # type: ignore
else:
    anthropic = _cast(_Any, _Any)
import argparse as argparse
import array as array
if _TYPE_CHECKING:
    import azure.identity as azure_identity  # type: ignore
else:
    azure_identity = _cast(_Any, _Any)
import base64 as base64
if _TYPE_CHECKING:
    import bokeh as bokeh  # type: ignore
else:
    bokeh = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import boto3 as boto3  # type: ignore
else:
    boto3 = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import bs4 as bs4  # type: ignore
else:
    bs4 = _cast(_Any, _Any)
import bz2 as bz2
import calendar as calendar
if _TYPE_CHECKING:
    import catboost as catboost  # type: ignore
else:
    catboost = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import click as click  # type: ignore
else:
    click = _cast(_Any, _Any)
import collections as collections
import contextlib as contextlib
import csv as csv
if _TYPE_CHECKING:
    import cupy as cupy  # type: ignore
else:
    cupy = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import cv2 as cv2  # type: ignore
else:
    cv2 = _cast(_Any, _Any)
import dataclasses as dataclasses
if _TYPE_CHECKING:
    import datasets as datasets  # type: ignore
else:
    datasets = _cast(_Any, _Any)
import datetime as datetime
if _TYPE_CHECKING:
    import dateutil as dateutil  # type: ignore
else:
    dateutil = _cast(_Any, _Any)
import decimal as decimal
if _TYPE_CHECKING:
    import django as django  # type: ignore
else:
    django = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import dotenv as dotenv  # type: ignore
else:
    dotenv = _cast(_Any, _Any)
import enum as enum
if _TYPE_CHECKING:
    import fastapi as fastapi  # type: ignore
else:
    fastapi = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import flask as flask  # type: ignore
else:
    flask = _cast(_Any, _Any)
import fnmatch as fnmatch
import fractions as fractions
import functools as functools
if _TYPE_CHECKING:
    import google.cloud.storage as gcs  # type: ignore
else:
    gcs = _cast(_Any, _Any)
import glob as glob
import gzip as gzip
import hashlib as hashlib
import hmac as hmac
if _TYPE_CHECKING:
    import httpx as httpx  # type: ignore
else:
    httpx = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import hypothesis as hypothesis  # type: ignore
else:
    hypothesis = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import imageio as imageio  # type: ignore
else:
    imageio = _cast(_Any, _Any)
import itertools as itertools
if _TYPE_CHECKING:
    import jax as jax  # type: ignore
else:
    jax = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import jinja2 as jinja2  # type: ignore
else:
    jinja2 = _cast(_Any, _Any)
import json as json
if _TYPE_CHECKING:
    import keras as keras  # type: ignore
else:
    keras = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import librosa as librosa  # type: ignore
else:
    librosa = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import lightgbm as lightgbm  # type: ignore
else:
    lightgbm = _cast(_Any, _Any)
import logging as logging
if _TYPE_CHECKING:
    import lxml as lxml  # type: ignore
else:
    lxml = _cast(_Any, _Any)
import lzma as lzma
import math as math
if _TYPE_CHECKING:
    import matplotlib as matplotlib  # type: ignore
else:
    matplotlib = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import numpy as np  # type: ignore
else:
    np = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import openai as openai  # type: ignore
else:
    openai = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import orjson as orjson  # type: ignore
else:
    orjson = _cast(_Any, _Any)
import os as os
import pathlib as pathlib
if _TYPE_CHECKING:
    import pandas as pd  # type: ignore
else:
    pd = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import playwright as playwright  # type: ignore
else:
    playwright = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import plotly as plotly  # type: ignore
else:
    plotly = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import polars as polars  # type: ignore
else:
    polars = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import psycopg as psycopg  # type: ignore
else:
    psycopg = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import pyarrow as pyarrow  # type: ignore
else:
    pyarrow = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import pydantic as pydantic  # type: ignore
else:
    pydantic = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import pydantic_settings as pydantic_settings  # type: ignore
else:
    pydantic_settings = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import pymongo as pymongo  # type: ignore
else:
    pymongo = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import pytest as pytest  # type: ignore
else:
    pytest = _cast(_Any, _Any)
import random as random
import re as re
if _TYPE_CHECKING:
    import redis as redis  # type: ignore
else:
    redis = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import requests as requests  # type: ignore
else:
    requests = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import rich as rich  # type: ignore
else:
    rich = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import scipy as scipy  # type: ignore
else:
    scipy = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import scrapy as scrapy  # type: ignore
else:
    scrapy = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import seaborn as seaborn  # type: ignore
else:
    seaborn = _cast(_Any, _Any)
import secrets as secrets
if _TYPE_CHECKING:
    import selenium as selenium  # type: ignore
else:
    selenium = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import sentence_transformers as sentence_transformers  # type: ignore
else:
    sentence_transformers = _cast(_Any, _Any)
import shutil as shutil
if _TYPE_CHECKING:
    import skimage as skimage  # type: ignore
else:
    skimage = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import sklearn as sklearn  # type: ignore
else:
    sklearn = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import soundfile as soundfile  # type: ignore
else:
    soundfile = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import sqlalchemy as sqlalchemy  # type: ignore
else:
    sqlalchemy = _cast(_Any, _Any)
import sqlite3 as sqlite3
if _TYPE_CHECKING:
    import starlette as starlette  # type: ignore
else:
    starlette = _cast(_Any, _Any)
import statistics as statistics
import string as string
import struct as struct
if _TYPE_CHECKING:
    import sympy as sympy  # type: ignore
else:
    sympy = _cast(_Any, _Any)
import tarfile as tarfile
import tempfile as tempfile
if _TYPE_CHECKING:
    import tensorflow as tensorflow  # type: ignore
else:
    tensorflow = _cast(_Any, _Any)
import textwrap as textwrap
import time as time
if _TYPE_CHECKING:
    import tokenizers as tokenizers  # type: ignore
else:
    tokenizers = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import torch as torch  # type: ignore
else:
    torch = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import transformers as transformers  # type: ignore
else:
    transformers = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import typer as typer  # type: ignore
else:
    typer = _cast(_Any, _Any)
import typing as typing
import unicodedata as unicodedata
if _TYPE_CHECKING:
    import uvicorn as uvicorn  # type: ignore
else:
    uvicorn = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import websockets as websockets  # type: ignore
else:
    websockets = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import xgboost as xgboost  # type: ignore
else:
    xgboost = _cast(_Any, _Any)
if _TYPE_CHECKING:
    import yaml as yaml  # type: ignore
else:
    yaml = _cast(_Any, _Any)
import zipfile as zipfile

class _AnshPyCategory_ai(_Protocol):
    anthropic: _Any
    openai: _Any

ai: _AnshPyCategory_ai

class _AnshPyCategory_archive(_Protocol):
    bz2: _Any
    gzip: _Any
    lzma: _Any
    tarfile: _Any
    zipfile: _Any

archive: _AnshPyCategory_archive

class _AnshPyCategory_audio(_Protocol):
    librosa: _Any
    soundfile: _Any

audio: _AnshPyCategory_audio

class _AnshPyCategory_cloud(_Protocol):
    azure_identity: _Any
    boto3: _Any
    gcs: _Any

cloud: _AnshPyCategory_cloud

class _AnshPyCategory_configuration(_Protocol):
    dotenv: _Any
    pydantic_settings: _Any
    yaml: _Any

configuration: _AnshPyCategory_configuration

class _AnshPyCategory_data(_Protocol):
    array: _Any
    collections: _Any
    csv: _Any
    json: _Any
    np: _Any
    orjson: _Any
    pd: _Any
    polars: _Any
    pyarrow: _Any

data: _AnshPyCategory_data

class _AnshPyCategory_database(_Protocol):
    alembic: _Any
    psycopg: _Any
    pymongo: _Any
    redis: _Any
    sqlalchemy: _Any
    sqlite3: _Any

database: _AnshPyCategory_database

class _AnshPyCategory_dates(_Protocol):
    calendar: _Any
    datetime: _Any
    dateutil: _Any
    time: _Any

dates: _AnshPyCategory_dates

class _AnshPyCategory_devtools(_Protocol):
    argparse: _Any
    click: _Any
    logging: _Any
    rich: _Any
    typer: _Any

devtools: _AnshPyCategory_devtools

class _AnshPyCategory_encoding(_Protocol):
    base64: _Any
    struct: _Any

encoding: _AnshPyCategory_encoding

class _AnshPyCategory_filesystem(_Protocol):
    fnmatch: _Any
    glob: _Any
    os: _Any
    pathlib: _Any
    shutil: _Any
    tempfile: _Any

filesystem: _AnshPyCategory_filesystem

class _AnshPyCategory_image(_Protocol):
    PIL: _Any
    cv2: _Any
    imageio: _Any
    skimage: _Any

image: _AnshPyCategory_image

class _AnshPyCategory_ml(_Protocol):
    catboost: _Any
    cupy: _Any
    datasets: _Any
    jax: _Any
    keras: _Any
    lightgbm: _Any
    sentence_transformers: _Any
    sklearn: _Any
    tensorflow: _Any
    tokenizers: _Any
    torch: _Any
    transformers: _Any
    xgboost: _Any

ml: _AnshPyCategory_ml

class _AnshPyCategory_runtime(_Protocol):
    contextlib: _Any
    dataclasses: _Any
    enum: _Any
    functools: _Any
    itertools: _Any
    typing: _Any

runtime: _AnshPyCategory_runtime

class _AnshPyCategory_science(_Protocol):
    decimal: _Any
    fractions: _Any
    math: _Any
    scipy: _Any
    statistics: _Any
    sympy: _Any

science: _AnshPyCategory_science

class _AnshPyCategory_security(_Protocol):
    hashlib: _Any
    hmac: _Any
    secrets: _Any

security: _AnshPyCategory_security

class _AnshPyCategory_stdlib(_Protocol):
    random: _Any

stdlib: _AnshPyCategory_stdlib

class _AnshPyCategory_template(_Protocol):
    jinja2: _Any

template: _AnshPyCategory_template

class _AnshPyCategory_testing(_Protocol):
    hypothesis: _Any
    pytest: _Any

testing: _AnshPyCategory_testing

class _AnshPyCategory_text(_Protocol):
    re: _Any
    string: _Any
    textwrap: _Any
    unicodedata: _Any

text: _AnshPyCategory_text

class _AnshPyCategory_validation(_Protocol):
    pydantic: _Any

validation: _AnshPyCategory_validation

class _AnshPyCategory_visualization(_Protocol):
    bokeh: _Any
    matplotlib: _Any
    plotly: _Any
    seaborn: _Any

visualization: _AnshPyCategory_visualization

class _AnshPyCategory_web(_Protocol):
    aiohttp: _Any
    bs4: _Any
    django: _Any
    fastapi: _Any
    flask: _Any
    httpx: _Any
    lxml: _Any
    playwright: _Any
    requests: _Any
    scrapy: _Any
    selenium: _Any
    starlette: _Any
    uvicorn: _Any
    websockets: _Any

web: _AnshPyCategory_web

