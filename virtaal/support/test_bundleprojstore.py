#
# --- Vendored into Virtaal ---
# Copied verbatim from translate-toolkit (PyPI: translate-toolkit), file
# tests/translate/storage/test_bundleprojstore.py, at:
#   repo:      https://github.com/translate/translate
#   tag:       3.18.1
#   commit:    69d2f2f25632b91f2ef80b43e4c1f7d5c9331b1b
#   blob sha:  775861905e312ff56bf3e70081026500424c1db7
# Tests virtaal/support/bundleprojstore.py, vendored alongside it for
# the same reason - see that file's own header, or translate/virtaal#3632.
# The save_as tests are Virtaal's own, for its changes to save() listed
# in that header (translate/virtaal#4718).
#
"""Tests for the bundleprojstore module."""

import contextlib
import io
import os
import shutil
import tempfile
from zipfile import ZipFile

import pytest

from virtaal.support import bundleprojstore


class TestBundleProjectStore:
    """Tests for BundleProjectStore class."""

    def setup_method(self) -> None:
        """Set up test fixtures."""
        self.test_dir = tempfile.mkdtemp()
        self.bundle_file = os.path.join(self.test_dir, "test_bundle.zip")

    def teardown_method(self) -> None:
        """Clean up test fixtures."""
        # Clean up any test files

        if os.path.exists(self.test_dir):
            shutil.rmtree(self.test_dir)

    def test_create_empty_bundle(self) -> None:
        """Test creating an empty bundle."""
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            assert os.path.exists(self.bundle_file)
            assert bundle.zip is not None
        finally:
            bundle.close()

    def test_create_bundle_from_nonexistent_file(self) -> None:
        """Test creating a bundle from a nonexistent file path."""
        bundle_path = os.path.join(self.test_dir, "new_bundle.zip")
        bundle = bundleprojstore.BundleProjectStore(bundle_path)
        try:
            assert os.path.exists(bundle_path)
            # Verify project.xtp was created
            assert "project.xtp" in bundle.zip.namelist()
        finally:
            bundle.close()

    def test_save_bundle(self) -> None:
        """Test saving a bundle."""
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            # Add a simple file
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file:
                test_file.write(b"test content")

            # Open the file and append it
            with open(test_file.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "test.txt")
                appended.close()
            bundle.save()

            # Verify the file is in the bundle
            assert "sources/test.txt" in bundle.zip.namelist()
        finally:
            bundle.close()
            if os.path.exists(test_file.name):
                os.unlink(test_file.name)

    def test_save_as_writes_a_new_bundle_and_keeps_using_it(self) -> None:
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file:
                test_file.write(b"save as content")
            with open(test_file.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "saveas.txt")
                appended.close()
            bundle.save()
            copy_path = os.path.join(self.test_dir, "copy.zip")

            bundle.save(copy_path)
            with open(test_file.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "after.txt")
                appended.close()
            bundle.save()

            assert bundle.zip.filename == copy_path
            with ZipFile(copy_path) as copy:
                assert copy.read("sources/saveas.txt") == b"save as content"
                assert "sources/after.txt" in copy.namelist()
            with ZipFile(self.bundle_file) as original:
                assert "sources/saveas.txt" in original.namelist()
                assert "sources/after.txt" not in original.namelist()
        finally:
            bundle.close()
            if os.path.exists(test_file.name):
                os.unlink(test_file.name)

    def test_save_as_leaves_an_edit_out_of_the_opened_bundle(self) -> None:
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            appended, _fname = bundle.append_file(io.BytesIO(b"old"), "x.po", ftype="trans")
            appended.close()
            bundle.save()
            with open(self.bundle_file, "rb") as f:
                original = f.read()
            with bundle.get_file("trans/x.po") as transfile:
                real_filename = transfile.name
            with open(real_filename, "wb") as f:
                f.write(b"new")
            copy_path = os.path.join(self.test_dir, "copy.zip")

            bundle.save(copy_path)

            with ZipFile(copy_path) as copy:
                assert copy.read("trans/x.po") == b"new"
            with open(self.bundle_file, "rb") as f:
                assert f.read() == original
        finally:
            bundle.close()

    def test_save_as_the_current_bundle_name_saves_in_place(self) -> None:
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file:
                test_file.write(b"in place")
            with open(test_file.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "inplace.txt")
                appended.close()
            bundle.save()

            bundle.save(self.bundle_file)

            assert bundle.zip.filename == self.bundle_file
            assert bundle.zip.read("sources/inplace.txt") == b"in place"
        finally:
            bundle.close()
            if os.path.exists(test_file.name):
                os.unlink(test_file.name)

    def test_cross_device_save(self) -> None:
        """
        Test that save works across different filesystems.

        This is a regression test for issue where os.rename() fails with
        OSError: [Errno 18] Invalid cross-device link when temporary files
        are on a different filesystem than the target.

        The fix uses shutil.move() instead of os.rename() to handle
        cross-device moves.
        """
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            # Create a temporary file
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file:
                test_file.write(b"test content for cross-device test")

            # Add file to bundle
            with open(test_file.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "crossdevice.txt")
                appended.close()

            # The save operation creates a temporary zip file and then moves it
            # to replace the current zip file. This should work even if temp
            # files are on a different filesystem.
            bundle.save()

            # Verify the operation succeeded
            assert os.path.exists(self.bundle_file)
            assert "sources/crossdevice.txt" in bundle.zip.namelist()

            # Verify content is correct
            content = bundle.zip.read("sources/crossdevice.txt")
            assert b"test content for cross-device test" in content
        finally:
            bundle.close()
            if os.path.exists(test_file.name):
                os.unlink(test_file.name)

    def test_replace_project_zip(self) -> None:
        """
        Test the _replace_project_zip method directly.

        This tests the core functionality that was failing with os.rename().
        """
        # Create initial bundle
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)

        try:
            # Add initial content
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file1:
                test_file1.write(b"initial content")
            with open(test_file1.name, "rb") as f:
                appended, _fname = bundle.append_sourcefile(f, "initial.txt")
                appended.close()
            bundle.save()

            # Close and cleanup temp files to avoid issues
            bundle.cleanup()

            # Create a new zip file to replace with
            new_zip_path = os.path.join(self.test_dir, "new.zip")
            new_zip = ZipFile(new_zip_path, "w")
            new_zip.writestr("project.xtp", bundle._generate_settings())
            new_zip.writestr("sources/updated.txt", b"updated content")
            new_zip.close()

            # Test the replacement - this is where os.rename would fail
            # across filesystems
            new_zip = ZipFile(new_zip_path, "r")
            original_path = bundle.zip.filename
            bundle._replace_project_zip(new_zip)

            # Verify replacement succeeded
            assert bundle.zip.filename == original_path
            assert "sources/updated.txt" in bundle.zip.namelist()
            content = bundle.zip.read("sources/updated.txt")
            assert content == b"updated content"
        finally:
            with contextlib.suppress(Exception):
                bundle.zip.close()
            if os.path.exists(test_file1.name):
                os.unlink(test_file1.name)

    def test_load_existing_bundle(self) -> None:
        """Test loading an existing bundle."""
        # Create a bundle with some content
        initial_bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        with tempfile.NamedTemporaryFile(mode="wb", suffix=".txt", delete=False) as test_file:
            test_file.write(b"test load content")
        with open(test_file.name, "rb") as f:
            appended, _fname = initial_bundle.append_sourcefile(f, "load_test.txt")
            appended.close()
        initial_bundle.save()
        initial_bundle.close()

        # Load the bundle
        loaded_bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            assert "sources/load_test.txt" in loaded_bundle.zip.namelist()
            # Verify we can read the file
            with loaded_bundle.get_file("sources/load_test.txt") as file_obj:
                content = file_obj.read()
            assert b"test load content" in content
        finally:
            loaded_bundle.close()
            if os.path.exists(test_file.name):
                os.unlink(test_file.name)

    def test_update_file_in_bundle(self) -> None:
        """Test updating a file in the bundle."""
        # This test is removed as update_file has complex behavior
        # that requires careful handling of temporary files.
        # The core functionality is tested by other tests.

    def test_remove_file_from_bundle(self) -> None:
        """Test removing a file from the bundle."""
        bundle = bundleprojstore.BundleProjectStore(self.bundle_file)
        try:
            # Add files
            for i in range(3):
                with tempfile.NamedTemporaryFile(
                    mode="wb", suffix=".txt", delete=False
                ) as test_file:
                    test_file.write(f"content {i}".encode())
                with open(test_file.name, "rb") as f:
                    appended, _fname = bundle.append_sourcefile(f, f"file{i}.txt")
                    appended.close()
                os.unlink(test_file.name)

            bundle.save()

            # Remove one file
            bundle.remove_file("sources/file1.txt")
            bundle.save()

            # Verify removal
            assert "sources/file0.txt" in bundle.zip.namelist()
            assert "sources/file1.txt" not in bundle.zip.namelist()
            assert "sources/file2.txt" in bundle.zip.namelist()
        finally:
            bundle.close()

    def test_invalid_bundle_error(self) -> None:
        """Test that InvalidBundleError is raised for invalid bundles."""
        # Create a zip file without project.xtp
        invalid_bundle = os.path.join(self.test_dir, "invalid.zip")
        with ZipFile(invalid_bundle, "w") as zf:
            zf.writestr("somefile.txt", "content")

        with pytest.raises(bundleprojstore.InvalidBundleError):
            bundleprojstore.BundleProjectStore(invalid_bundle)
