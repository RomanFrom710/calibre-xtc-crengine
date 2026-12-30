"""Orientation geometry and image rotation helpers for Xteink displays."""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image

from .constants import ORIENTATIONS


@dataclass(frozen=True)
class OrientationConfig:
    """Describes rendering vs. physical screen dimensions and final rotation.

    In landscape modes content is laid out at swapped dimensions (H x W) so
    text reflows naturally, then rotated to match the physical W x H panel.
    """

    orientation: str
    phys_width: int
    phys_height: int
    render_width: int
    render_height: int
    rotation_ccw_degrees: int

    @classmethod
    def from_dimensions(
        cls,
        width: int,
        height: int,
        orientation: str = "portrait",
    ) -> OrientationConfig:
        """Build an OrientationConfig from physical panel dimensions."""
        if width <= 0 or height <= 0:
            raise ValueError(f"Dimensions must be positive, got {width}x{height}")
        if orientation not in ORIENTATIONS:
            valid = ", ".join(ORIENTATIONS)
            raise ValueError(f"Invalid orientation {orientation!r}; expected one of: {valid}")

        if orientation == "portrait":
            return cls(orientation, width, height, width, height, 0)
        if orientation == "portrait-inverted":
            return cls(orientation, width, height, width, height, 180)
        if orientation == "landscape-right":
            # Device held rotated 90 deg CW: store page rotated 90 deg CCW.
            return cls(orientation, width, height, height, width, 90)
        # landscape-left: device held rotated 90 deg CCW: store page rotated 90 deg CW (270 CCW).
        return cls(orientation, width, height, height, width, 270)

    @property
    def is_landscape(self) -> bool:
        """Return True when layout dimensions are swapped relative to the panel."""
        return self.orientation in ("landscape-right", "landscape-left")

    def apply_to_image(self, img: Image.Image) -> Image.Image:
        """Rotate a rendered page image into physical panel orientation."""
        expected = (self.render_width, self.render_height)
        if img.size != expected:
            raise ValueError(
                f"Expected rendered image size {expected[0]}x{expected[1]} "
                f"for orientation {self.orientation!r}, got {img.size[0]}x{img.size[1]}"
            )

        if self.rotation_ccw_degrees == 0:
            return img.copy()
        if self.rotation_ccw_degrees == 90:
            return img.transpose(Image.Transpose.ROTATE_90)
        if self.rotation_ccw_degrees == 180:
            return img.transpose(Image.Transpose.ROTATE_180)
        if self.rotation_ccw_degrees == 270:
            return img.transpose(Image.Transpose.ROTATE_270)
        raise ValueError(f"Unsupported rotation angle: {self.rotation_ccw_degrees}")
