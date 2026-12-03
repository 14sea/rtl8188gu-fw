ENTRY(fw_entry)

MEMORY
{
    RAM (rwx) : ORIGIN = 0x00150000, LENGTH = 192K
}

SECTIONS
{
    .text :
    {
        KEEP(*(.text.entry))
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > RAM

    .data :
    {
        *(.data*)
        . = ALIGN(4);
    } > RAM

    .bss (NOLOAD) :
    {
        __bss_start__ = .;
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        __bss_end__ = .;
    } > RAM

    _end = .;
}
