"""Build the local Kizhakku Pookkum practice tracks and score."""

from .flower import render_chart
from .sakhi import arrange

if __name__ == "__main__":
    render_chart("kizhakku", arrange)
