"""Shared engine for *package mods* (mods that patch a game XAPK and re-sign it).

- :mod:`pkgcore.xapk`     download / unpack / zipalign + sign / repack pipeline, common CLI options
- :mod:`pkgcore.zipio`    safe ways to rewrite entries of an APK (zip) file
- :mod:`pkgcore.binpatch` declarative, signature-based patches for native libraries
- :mod:`pkgcore.il2cpp`   lightweight ARM64 ELF + ``global-metadata.dat`` symbol/decryption resolver
"""
