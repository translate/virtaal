#
# Copyright 2010 Zuza Software Foundation
#
# This file is part of the Translate Toolkit.
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <http://www.gnu.org/licenses/>.
#
# --- Vendored into Virtaal ---
# Copied verbatim from translate-toolkit (PyPI: translate-toolkit), file
# translate/storage/bundleprojstore.py, at:
#   repo:      https://github.com/translate/translate
#   tag:       3.18.1
#   commit:    69d2f2f25632b91f2ef80b43e4c1f7d5c9331b1b
#   blob sha:  baae1a8a3ead9e21630204e15cdc566c2c27bd83
# Removed from translate-toolkit between releases 3.18.1 and 3.19.0
# ("chore: drop project storage - This was not used by any tools and is
# not maintained", issue translate/translate#4018), along with its
# siblings project.py and projstore.py.
# Virtaal's own project/bundle file support (open_file()'s .zip branch,
# save_file()'s project branch) still needs it, so it's vendored rather
# than dropped - see translate/virtaal#3632.
# _update_from_tempfiles()'s open() was changed to binary mode - see
# translate/virtaal#3609. update_file() adds a project file missing from
# the archive instead of failing - see translate/virtaal#4533.
# save(filename) saves to and keeps using filename instead of moving the
# new archive over the opened one. A bundle that can't be written to opens
# read-only, keeps changes in temporary files and can only be saved under
# another name - see translate/virtaal#4713.
# Saving under another name leaves the opened archive unchanged;
# stage_file() keeps an edit for it - see translate/virtaal#4718.
# remove_file() refuses a read-only archive before changing anything.
# append_file(), save() and _load_settings() close the handles they open.

import contextlib
import errno
import os
from shutil import copyfileobj, move
from tempfile import mkstemp
from zipfile import ZipFile

from virtaal.support.projstore import FileNotInProjectError, ProjectStore

__all__ = ("BundleProjectStore", "InvalidBundleError")


class InvalidBundleError(Exception):
    pass


class BundleProjectStore(ProjectStore):
    """Represents a translate project bundle (zip archive)."""

    # INITIALIZERS #
    def __init__(self, fname) -> None:
        super().__init__()
        self._tempfiles = {}
        if fname and os.path.isfile(fname):
            self.load(fname)
        else:
            self.zip = ZipFile(fname, "w")
            self.save()
            self.zip.close()
            self.zip = ZipFile(fname, "a")

    # METHODS #
    def append_file(self, afile, fname, ftype="trans", delete_orig=False):
        """
        Append the given file to the project with the given filename, marked
        to be of type ``ftype`` ('src', 'trans', 'tgt').

        :param delete_orig: If ``True``, as set by
                            :meth:`~translate.storage.Project.convert_forward`,
                            ``afile`` is deleted after appending, if
                            possible.

        .. note:: For this implementation, the appended file will be deleted
                  from disk if ``delete_orig`` is ``True``.
        """
        if fname and fname in self.zip.namelist():
            raise ValueError(f"File already in bundle archive: {fname}")
        if not fname and isinstance(afile, str) and afile in self.zip.namelist():
            raise ValueError(f"File already in bundle archive: {afile}")

        given = afile
        afile, fname = super().append_file(afile, fname, ftype)
        try:
            self._zip_add(fname, afile)
        finally:
            if afile is not given:
                # Opened from a path by the base class: done with it, and it
                # mustn't be held open while it's deleted below.
                afile.close()

        if delete_orig and hasattr(afile, "name") and afile.name not in self._tempfiles:
            with contextlib.suppress(Exception):
                os.unlink(afile.name)

        return self.get_file(fname), fname

    def remove_file(self, fname, ftype=None) -> None:
        """Remove the file with the given project name from the project."""
        if self.read_only:
            # Before changing anything, so memory and archive stay in step.
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), self.zip.filename)
        super().remove_file(fname, ftype)
        self._zip_delete([fname])
        tempfiles = [tmpf for tmpf, prjf in self._tempfiles.items() if prjf == fname]
        if tempfiles:
            for tmpf in tempfiles:
                with contextlib.suppress(Exception):
                    os.unlink(tmpf)
                del self._tempfiles[tmpf]

    def close(self) -> None:
        if not self.read_only:
            super().close()  # saves
        self.cleanup()
        self.zip.close()

    def cleanup(self) -> None:
        """Clean up our mess: remove temporary files."""
        super().cleanup()
        for tempfname in self._tempfiles:
            if os.path.isfile(tempfname):
                os.unlink(tempfname)
        self._tempfiles = {}

    def get_file(self, fname):  # ty:ignore[invalid-method-override]
        """
        Retrieve a project file (source, translation or target file) from
        the project archive.
        """
        retfile = None
        if fname in self._files or fname in self.zip.namelist():
            # Check if the file has not already been extracted to a temp file
            tempfname = [tfn for tfn, tname in self._tempfiles.items() if tname == fname]
            if tempfname and os.path.isfile(tempfname[0]):
                tempfname = tempfname[0]
            else:
                tempfname = ""
            if not tempfname:
                # Extract the file to a temporary file
                with self.zip.open(fname) as zfile:
                    tempfname = os.path.split(fname)[-1]
                    tempfd, tempfname = mkstemp(suffix=f"_{tempfname}")
                    os.close(tempfd)
                    with open(tempfname, "wb") as handle:
                        copyfileobj(zfile, handle)
            # The caller closes it.
            retfile = open(tempfname, "rb")  # noqa: SIM115
            self._tempfiles[tempfname] = fname

        if not retfile:
            raise FileNotInProjectError(fname)
        return retfile

    def get_proj_filename(self, realfname):
        """Try and find a project file name for the given real file name."""
        try:
            fname = super().get_proj_filename(realfname)
        except ValueError:
            fname = None
        if fname:
            return fname
        if realfname in self._tempfiles:
            return self._tempfiles[realfname]
        raise ValueError(f"Real file not in project store: {realfname}")

    def load(self, zipname) -> None:
        """Load the bundle project from the zip file of the given name."""
        self.zip = ZipFile(zipname, mode="a" if os.access(zipname, os.W_OK) else "r")
        self._load_settings()

        append_section = {
            "sources": self._sourcefiles.append,
            "targets": self._targetfiles.append,
            "transfiles": self._transfiles.append,
        }
        for section in ("sources", "targets", "transfiles"):
            if section in self.settings:
                for fname in self.settings[section]:
                    append_section[section](fname)
                    self._files[fname] = None

    def save(self, filename=None) -> None:  # ty:ignore[invalid-method-override]
        """Save all project files to the bundle zip file."""
        if filename and os.path.abspath(filename) == os.path.abspath(self.zip.filename):
            filename = None
        if not filename:
            if self.read_only:
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), self.zip.filename)
            self._update_from_tempfiles()
        newzip = ZipFile(filename, "w") if filename else self._create_temp_zipfile()

        # Write project file for the new zip bundle
        newzip.writestr("project.xtp", self._generate_settings())
        # Copy project files from project to the new zip file
        project_files = self._sourcefiles + self._transfiles + self._targetfiles
        for fname in project_files:
            with self.get_file(fname) as handle:
                newzip.writestr(fname, handle.read())
        # Copy any extra (non-project) files from the current zip
        for fname in self.zip.namelist():
            if fname in project_files or fname == "project.xtp":
                continue
            newzip.writestr(fname, self.zip.read(fname))

        if filename:
            newzip.close()
            self.zip.close()
            self.zip = ZipFile(filename, mode="a")
        else:
            self._replace_project_zip(newzip)

    def update_file(self, pfname, infile) -> None:
        """
        Updates the file with the given project file name with the contents
        of ``infile``.

        :returns: the results from :meth:`BundleProjStore.append_file`.
        """
        if pfname not in self._files:
            raise FileNotInProjectError(pfname)

        if pfname in self.zip.namelist() and not self.read_only:
            self._zip_delete([pfname])
        self._zip_add(pfname, infile)

    def stage_file(self, pfname, infile) -> None:
        """
        Keep the contents of ``infile`` as project file ``pfname`` in its
        temporary file, without changing the archive, for :meth:`save`
        under another name to pick up.
        """
        if pfname not in self._files:
            raise FileNotInProjectError(pfname)
        if hasattr(infile, "seek"):
            infile.seek(0)
        self._keep_in_tempfile(pfname, infile)

    @property
    def read_only(self):
        """Whether the archive was opened read-only."""
        return self.zip.mode == "r"

    def _load_settings(self) -> None:  # ty:ignore[invalid-method-override]
        """Grab the project.xtp file from the zip file and load it."""
        if "project.xtp" not in self.zip.namelist():
            raise InvalidBundleError("Not a translate project bundle")
        with self.zip.open("project.xtp") as settings:
            super()._load_settings(settings.read())

    @staticmethod
    def _create_temp_zipfile():
        """Create a new zip file with a temporary file name (with mode 'w')."""
        newzipfd, newzipfname = mkstemp(prefix="translate_bundle", suffix=".zip")
        os.close(newzipfd)
        return ZipFile(newzipfname, "w")

    def _replace_project_zip(self, zfile) -> None:
        """
        Replace the currently used zip file (``self.zip``) with the given
        zip file. Basically, ``os.rename(zfile.filename,
        self.zip.filename)``.
        """
        if not zfile.fp.closed:
            zfile.close()
        if not self.zip.fp.closed:  # ty:ignore[possibly-missing-attribute]
            self.zip.close()
        move(zfile.filename, self.zip.filename)  # ty:ignore[invalid-argument-type]
        self.zip = ZipFile(self.zip.filename, mode="a")  # ty:ignore[no-matching-overload]

    def _update_from_tempfiles(self) -> None:
        """Update project files from temporary files."""
        for tempfname, value in self._tempfiles.items():
            with open(tempfname, 'rb') as tmp:
                self.update_file(value, tmp)

    def _zip_add(self, pfname, infile) -> None:
        """Add the contents of ``infile`` to the zip with file name ``pfname``."""
        if hasattr(infile, "seek"):
            infile.seek(0)
        if self.read_only:
            self._keep_in_tempfile(pfname, infile)
            return
        self.zip.writestr(pfname, infile.read())
        # Clear the cached file object to force the file to be read from the
        # zip file.
        self._files[pfname] = None

    def _keep_in_tempfile(self, pfname, infile) -> None:
        """Keep the contents of ``infile`` as project file ``pfname`` in its
        temporary file, for a read-only archive."""
        tempfname = next((t for t, name in self._tempfiles.items() if name == pfname), None)
        infname = getattr(infile, "name", None)
        if tempfname and isinstance(infname, str) and os.path.abspath(infname) == tempfname:
            # Already there: the caller passed the extracted file itself.
            self._files[pfname] = None
            return
        data = infile.read()
        if not tempfname:
            tempfd, tempfname = mkstemp(suffix=f"_{os.path.split(pfname)[-1]}")
            os.close(tempfd)
        with open(tempfname, "wb") as handle:
            handle.write(data)
        self._tempfiles[tempfname] = pfname
        self._files[pfname] = None

    def _zip_delete(self, fnames) -> None:
        """Delete the files with the given names from the zip file (``self.zip``)."""
        # Sanity checking
        if not isinstance(fnames, (list, tuple)):
            raise TypeError(f"fnames must be list or tuple: {fnames}")
        if not self.zip:
            raise ValueError("No zip file to work on")
        if self.read_only:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), self.zip.filename)
        zippedfiles = self.zip.namelist()
        for fn in fnames:
            if fn not in zippedfiles:
                raise KeyError(f"File not in zip archive: {fn}")

        newzip = self._create_temp_zipfile()
        newzip.writestr("project.xtp", self._generate_settings())

        for fname in zippedfiles:
            # Copy all files from self.zip that are not project.xtp (already
            # in the new zip file) or in fnames (they are to be removed, after
            # all.
            if fname in fnames or fname == "project.xtp":
                continue
            newzip.writestr(fname, self.zip.read(fname))

        self._replace_project_zip(newzip)
