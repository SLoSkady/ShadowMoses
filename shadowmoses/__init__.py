"""Shadow Moses — программа-«консоль»: вставляешь диск, и с SSD запускается игра."""

import logging

__version__ = "0.1.0"
APP_NAME = "Shadow Moses"

# Журнал настраивает app.py; без этого при тестах сообщения сыпались бы в консоль.
logging.getLogger(__name__).addHandler(logging.NullHandler())
