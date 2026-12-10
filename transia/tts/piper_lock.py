"""Pinned, hash-verified download list for the optional Piper runtime (generated from PyPI / python.org metadata).

Python: python.org "Windows embeddable package (64-bit)" 3.12.10 - the release page publishes an MD5 checksum only.
Wheels: PyPI file URLs with the SHA-256 digests PyPI publishes for them (Windows, CPython 3.12). Update together, then re-test.
"""
PIPER_VERSION = "1.9.0"
PIPER_SOURCE = "https://github.com/OHF-Voice/piper1-gpl"
PIPER_LICENSE = "GPL-3.0-or-later"
ALLOWED_PREFIXES = ("https://files.pythonhosted.org/", "https://www.python.org/ftp/python/")

PYTHON = {"version": "3.12.10", "name": "python-3.12.10-embed-amd64.zip",
          "url": "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
          "md5": "fe8ef205f2e9c3ba44d0cf9954e1abd3", "size": 11_100_000,   # size: from the release page (10.6 MB), approximate
          "license": "PSF-2.0", "home": "https://www.python.org/downloads/release/python-31210/"}

WHEELS = [
    {"name": "piper-tts", "version": "1.9.0", "filename": "piper_tts-1.9.0-cp39-abi3-win_amd64.whl", "size": 34797469,
     "url": "https://files.pythonhosted.org/packages/6a/49/c4a5386fabe03fb47f7cd27adada5f1446a152debc435d38684f4b6a2101/piper_tts-1.9.0-cp39-abi3-win_amd64.whl",
     "sha256": "58f34a4fb6e95f9a114edde28c3bce238e241e867ccebae0ac56f760f2e6d0f8"},
    {"name": "onnxruntime", "version": "1.32.0", "filename": "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl", "size": 16698767,
     "url": "https://files.pythonhosted.org/packages/a9/3e/27039badc39a1b01628b6b40b1ff1bf4a886e6dfb2f311c483606b7c86f7/onnxruntime-1.32.0-cp312-cp312-win_amd64.whl",
     "sha256": "efe7456952c243a05a53d5b8732953625144642c2f3989094277f6217f0c0c40"},
    {"name": "flatbuffers", "version": "25.12.19", "filename": "flatbuffers-25.12.19-py2.py3-none-any.whl", "size": 26661,
     "url": "https://files.pythonhosted.org/packages/e8/2d/d2a548598be01649e2d46231d151a6c56d10b964d94043a335ae56ea2d92/flatbuffers-25.12.19-py2.py3-none-any.whl",
     "sha256": "7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4"},
    {"name": "numpy", "version": "2.5.5", "filename": "numpy-2.5.5-cp312-cp312-win_amd64.whl", "size": 12580189,
     "url": "https://files.pythonhosted.org/packages/d1/71/b1ce51834c21020d189332979d38ba7350eb6cd7ca8c8ec424a663b0ca6f/numpy-2.5.5-cp312-cp312-win_amd64.whl",
     "sha256": "919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30"},
    {"name": "packaging", "version": "26.4", "filename": "packaging-26.4-py3-none-any.whl", "size": 140049,
     "url": "https://files.pythonhosted.org/packages/ba/7b/5504f91c9c2733f693d7759e50ede5d27119d4da7e5836c46d3b5ff81d56/packaging-26.4-py3-none-any.whl",
     "sha256": "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2"},
    {"name": "protobuf", "version": "7.37.0", "filename": "protobuf-7.37.0-cp310-abi3-win_amd64.whl", "size": 473735,
     "url": "https://files.pythonhosted.org/packages/2d/4f/8f5e5c666de369b3eb8d4db6419425c7bbc7dd1ff8cddad21b0030960772/protobuf-7.37.0-cp310-abi3-win_amd64.whl",
     "sha256": "ede61b5c93df06bbb412067ea5b07cd150e1eddafe368a4434186947a4ae4522"},
    {"name": "pathvalidate", "version": "3.3.1", "filename": "pathvalidate-3.3.1-py3-none-any.whl", "size": 24305,
     "url": "https://files.pythonhosted.org/packages/9a/70/875f4a23bfc4731703a5835487d0d2fb999031bd415e7d17c0ae615c18b7/pathvalidate-3.3.1-py3-none-any.whl",
     "sha256": "5263baab691f8e1af96092fa5137ee17df5bdfbd6cff1fcac4d6ef4bc2e1735f"},
]
