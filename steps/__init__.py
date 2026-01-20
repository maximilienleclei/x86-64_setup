from steps.a_wipe_partition_format import a_wipe_partition_format
from steps.b_create_mount_subvolumes import b_create_mount_subvolumes
from steps.c_mount_persistence_dirs import c_mount_persistence_dirs
from steps.d_setup_os_core import d_setup_os_core
from steps.e_enable_persistence_service import e_enable_persistence_service
from steps.f_setup_bootloader import f_setup_bootloader
from steps.g_setup_user import g_setup_user
from steps.h_install_packages import h_install_packages
from steps.i_enable_services import i_enable_services
from steps.j_configure_locale import j_configure_locale
from steps.k_configure_gpu import k_configure_gpu
from steps.l_configure_power import l_configure_power
from steps.m_copy_home_files import m_copy_home_files
from steps.n_setup_apps import n_setup_apps
from steps.o_configure_desktop import o_configure_desktop
from steps.p_setup_storage import p_setup_storage
from steps.q_setup_audio_driver import q_setup_audio_driver
from steps.z_cleanup import z_cleanup

__all__ = [
    "a_wipe_partition_format",
    "b_create_mount_subvolumes",
    "c_mount_persistence_dirs",
    "d_setup_os_core",
    "e_enable_persistence_service",
    "f_setup_bootloader",
    "g_setup_user",
    "h_install_packages",
    "i_enable_services",
    "j_configure_locale",
    "k_configure_gpu",
    "l_configure_power",
    "m_copy_home_files",
    "n_setup_apps",
    "o_configure_desktop",
    "p_setup_storage",
    "q_setup_audio_driver",
    "z_cleanup",
]
