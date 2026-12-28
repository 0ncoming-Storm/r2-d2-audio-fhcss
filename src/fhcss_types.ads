--  Shared types and constants for the FH-CSS acoustic modem.
with Interfaces; use Interfaces;

package Fhcss_Types with SPARK_Mode is
   Sample_Rate         : constant := 48_000;
   Bandwidth           : constant := 1_000;
   Base_Frequency      : constant := 625;
   Channel_Count       : constant := 3;
   Symbol_Alphabet     : constant := 16;
   Symbol_Samples      : constant := 1536;
   Symbol_Duration_Ms  : constant := 32;
   Preamble_Symbols    : constant := 32;
   Sfd_Symbols         : constant := 2;
   Header_Symbols      : constant := 4;
   Header_Repetitions  : constant := 3;
   Header_Wire_Symbols : constant := Header_Symbols * Header_Repetitions;
   Sync_Symbols        : constant := Preamble_Symbols + Sfd_Symbols;
   Max_Payload         : constant := 128;
   RS_Parity           : constant := 32;
   RS_Max_Errors       : constant := RS_Parity / 2;
   Max_Data_Bytes      : constant := Max_Payload + 2;
   Max_Codeword        : constant := Max_Data_Bytes + RS_Parity;
   Max_Payload_Symbols : constant := 2 * Max_Codeword;
   Max_Frame_Symbols   : constant :=
     Sync_Symbols + Header_Wire_Symbols + Max_Payload_Symbols;
   Default_Seed        : constant := 16#ACE1#;
   Signal_Amplitude    : constant := 0.7;
   Taper_Samples       : constant := 19;
   Pi                  : constant := 3.141592653589793;
   Two_Pi              : constant := 6.283185307179586;

   type Profile_Id is (Profile_Standard, Profile_Fast, Profile_Robust);

   subtype Unit_Float is Float range -1.0 .. 1.0;
   subtype Sample is Float range -2.0 .. 2.0;
   subtype Complex_Component is Float range -4.5 .. 4.5;

   subtype Channel_Index is Natural range 0 .. Channel_Count - 1;
   subtype Symbol_Value is Natural range 0 .. Symbol_Alphabet - 1;
   subtype Nibble is Natural range 0 .. 15;
   subtype Byte is Interfaces.Unsigned_8;
   subtype Word16 is Interfaces.Unsigned_16;
   subtype Payload_Length is Natural range 0 .. Max_Payload;
   subtype Payload_Symbol_Count is Natural range 2 * (RS_Parity + 2)
     .. Max_Payload_Symbols;
   subtype Frame_Count is Natural range
     Sync_Symbols + Header_Wire_Symbols + 2 * (RS_Parity + 2)
     .. Max_Frame_Symbols;

   type Complex is record
      Re : Complex_Component;
      Im : Complex_Component;
   end record;

   type Sample_Array is array (Natural range <>) of Sample;
   type Byte_Array is array (Natural range <>) of Byte;
   type Boolean_Array is array (Natural range <>) of Boolean;
   type Nibble_Array is array (Natural range <>) of Nibble;
   type Complex_Array is array (Natural range <>) of Complex;

   type Symbol_Plan is record
      Channel : Channel_Index;
      Value   : Symbol_Value;
      Down    : Boolean;
   end record;

   type Frame_Plan is array (0 .. Max_Frame_Symbols - 1) of Symbol_Plan;
end Fhcss_Types;
