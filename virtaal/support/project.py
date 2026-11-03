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
# translate/storage/project.py, at:
#   repo:      https://github.com/translate/translate
#   tag:       3.18.1
#   commit:    69d2f2f25632b91f2ef80b43e4c1f7d5c9331b1b
#   blob sha:  22738181dcb7664ea28bba3c03897a6140133ef5
# Removed from translate-toolkit between releases 3.18.1 and 3.19.0
# ("chore: drop project storage - This was not used by any tools and is
# not maintained", issue translate/translate#4018), along with its
# siblings bundleprojstore.py and projstore.py.
# Virtaal's own project/bundle file support (open_file()'s .zip branch,
# save_file()'s project branch) still needs it, so it's vendored rather
# than dropped - see translate/virtaal#3632.
# convert_forward() removes the previous output only once the conversion
# has worked, so a failed one doesn't drop it from the project.
# convert_forward(), export_file() and get_real_filename() close the files
# they get from the store, and convert_forward() takes a template's project
# file name as documented instead of unpacking the file it gets for it.

import os
from typing import cast

from translate.convert import factory as convert_factory

from virtaal.support.projstore import ProjectStore

__all__ = ("Project",)


def split_extensions(filename):
    """
    Split the given filename into a name and extensions part.  The
    extensions part is defined by any sequence of extensions, where an
    extension is a 3-letter, .-separated string or one of "po" or "properties".
    If the file name consists entirely out of extensions, the first part is
    assumed to be the file name and the rest extensions.
    """
    # FIXME: Isn't there a better place for this function?
    # XXX: Make sure that all extensions supported in translate.convert.factory
    #      that are not 3 letters long are added to the first "if" statement in
    #      split_extensions() below.
    filename_parts = filename.split(os.extsep)
    extensions = []
    for part in reversed(filename_parts):
        if len(part) != 3 and part not in {"po", "properties"}:
            break
        extensions.append(part)
    if not extensions:
        return filename, ""
    extensions.reverse()

    if len(extensions) == len(filename_parts):
        extensions = extensions[1:]
    return os.extsep.join(filename_parts[: -len(extensions)]), os.extsep.join(extensions)


class Project:
    """
    Manages a project store as well as the processes involved in a project
    workflow.
    """

    # INITIALIZERS #
    def __init__(self, projstore=None) -> None:
        if projstore is None:
            projstore = ProjectStore()
        self.store = projstore

    def __del__(self) -> None:
        if self.store:
            del self.store

    # METHODS #
    def add_source(self, srcfile, src_fname=None):
        """Proxy for ``self.store.append_sourcefile()``."""
        return self.store.append_sourcefile(srcfile, src_fname)

    def add_source_convert(self, srcfile, src_fname=None, convert_options=None, extension=None):
        """
        Convenience method that calls :meth:`~Project.add_source` and
        :meth:`~Project.convert_forward` and returns the results from both.
        """
        srcfile, srcfname = self.add_source(srcfile, src_fname)
        transfile, transfname = self.convert_forward(srcfname, convert_options=convert_options)
        return srcfile, srcfname, transfile, transfname

    def close(self) -> None:
        """
        Close underlying store.

        Proxy for ``self.store.close()``.
        """
        self.store.close()

    def convert_forward(self, input_fname: str, template=None, output_fname=None, **options):
        """
        Convert the given input file to the next type in the process.

        Source document (eg. ODT) -> Translation file (eg. XLIFF) ->
        Translated document (eg. ODT).

        :param input_fname: The project name of the file to convert
        :param convert_options: Passed as-is to
                                :meth:`translate.convert.factory.convert`.
        :returns 2-tuple: the converted file object and its project name.
        """
        inputfile = self.get_file(input_fname)
        # A template handle got from the store here, not one passed in.
        store_template = None
        templ_fname = None
        try:
            input_type = self.store.get_filename_type(input_fname)

            if input_type == "tgt":
                raise ValueError(f"Cannot convert a target document further: {input_fname}")

            if isinstance(template, str):
                templ_fname = template
                template = store_template = self.get_file(templ_fname)

            if template and not templ_fname:
                templ_fname = template.name

            # Check if we can determine a template from the conversion map
            if template is None:
                convert_map = self.store.convert_map
                if input_fname in convert_map:
                    templ_fname = convert_map[input_fname][1]
                    if templ_fname:
                        template = store_template = self.get_file(templ_fname)
                elif input_type == "trans":
                    # inputfile is a translatable file, so it needed to be converted
                    # from some input document. Let's try and use that document as a
                    # template for this conversion.
                    for in_name, (out_name, _tmpl_name) in self.store.convert_map.items():
                        if input_fname == out_name:
                            template = store_template = self.get_file(in_name)
                            templ_fname = in_name
                            break

            # Populate the conv_options dict with the options we can detect
            conv_options = {"in_fname": input_fname}

            # Removed only once the conversion has worked.
            old_output = None
            if input_fname in self.store.convert_map:
                out_name, _tmpl_name = self.store.convert_map[input_fname]
                if out_name in self.store._files and options.get("overwrite_output", True):
                    old_output = out_name

            converted_file, converted_ext = convert_factory.convert(
                inputfile,
                template=template,
                options=conv_options,
                convert_options=options.get("convert_options"),
            )
        finally:
            self._release(input_fname, inputfile)
            self._release(templ_fname, store_template)
        # Only .name is used from here on - close the handle now so the
        # unlink()/rename() below don't hit an open-file lock on Windows.
        converted_file.close()

        # Determine the file name and path where the output should be moved.
        if not output_fname:
            _dir, fname = os.path.split(input_fname)
            directory = ""
            if hasattr(inputfile, "name"):
                # Prefer to put it in the same directory as the input file
                directory, _fn = os.path.split(inputfile.name)
            else:
                # Otherwise put it in the current working directory
                directory = os.getcwd()
            output_fname = os.path.join(directory, fname)
        output_fname, output_ext = split_extensions(output_fname)
        output_ext_parts = output_ext.split(os.extsep)

        # Add the output suffix, if supplied
        if "output_suffix" in options:
            output_fname += options["output_suffix"]

        # Check if we are in the situation where the output has an extension
        # of, for example, .odt.xlf.odt. If so, we want to change that to only
        # .odt.
        if len(output_ext_parts) >= 2 and output_ext_parts[-2] == converted_ext:
            output_ext_parts = output_ext_parts[:-1]
        else:
            output_ext_parts.append(converted_ext)
        output_fname += os.extsep.join(["", *output_ext_parts])

        if os.path.isfile(output_fname):
            # If the output file already exist, we can't assume that it's safe
            # to overwrite it.
            os.unlink(converted_file.name)
            raise OSError(f"Output file already exists: {output_fname}")

        if old_output:
            try:
                self.remove_file(old_output)
            except Exception:
                os.unlink(converted_file.name)
                raise

        os.rename(converted_file.name, output_fname)

        output_type = cast("str", self.store.TYPE_INFO["next_type"][input_type])
        outputfile, output_fname = self.store.append_file(
            output_fname,
            None,
            ftype=output_type,
            delete_orig=True,
        )
        self.store.convert_map[input_fname] = (output_fname, templ_fname)

        return outputfile, output_fname

    def export_file(self, fname, destfname) -> None:
        """
        Export the file with the specified filename to the given
        destination.  This method will raise
        :exc:`~translate.storage.projstore.FileNotInProjectError` via the call
        to :meth:`~translate.storage.projstore.ProjectStore.get_file` if
        *fname* is not found in the project.
        """
        with open(destfname, "wb") as fp:
            handle = self.store.get_file(fname)
            try:
                fp.write(handle.read())
            finally:
                self._release(fname, handle)

    def get_file(self, fname):
        """
        Return store filename.

        Proxy for ``self.store.get_file()``.
        """
        return self.store.get_file(fname)

    def get_proj_filename(self, realfname):
        """
        Return project filename.

        Proxy for ``self.store.get_proj_filename()``.
        """
        return self.store.get_proj_filename(realfname)

    def get_real_filename(self, projfname):
        """Try and find a real file name for the given project file name."""
        projfile = self.get_file(projfname)
        rfname = getattr(projfile, "name", getattr(projfile, "filename", None))
        self._release(projfname, projfile)
        if rfname is None:
            raise ValueError(f"Project file has no real file: {projfname}")
        return rfname

    def _release(self, fname, handle) -> None:
        """
        Close a file got from the store's ``get_file()``, unless it's the
        object the store itself keeps for ``fname`` and closes later.
        """
        if handle is None or handle is getattr(self.store, "_files", {}).get(fname):
            return
        close = getattr(handle, "close", None)
        if close is not None:
            close()

    def remove_file(self, projfname, ftype=None) -> None:
        """
        Remove a file.

        Proxy for ``self.store.remove_file()``.
        """
        self.store.remove_file(projfname, ftype)

    def save(self, filename=None) -> None:
        """
        Save a store.

        Proxy for ``self.store.save()``.
        """
        self.store.save(filename)

    def update_file(self, proj_fname, infile) -> None:
        """
        Update a file.

        Proxy for ``self.store.update_file()``.
        """
        self.store.update_file(proj_fname, infile)
