"""The website's read data: built once per database window, kept in Redis.

``build`` reads Postgres and writes Redis (run by the snapshotter
service inside the window). ``model`` answers API requests from it, so
serving the site never wakes the database, and the site keeps working
from the last build when the database is down.
"""
