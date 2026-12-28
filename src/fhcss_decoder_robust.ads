--  Streaming FH-CSS receiver: preamble scan, sync, header and payload.
with Fhcss_Types; use Fhcss_Types;
with Fhcss_Lfsr; use Fhcss_Lfsr;

package Fhcss_Decoder_Robust with SPARK_Mode is
   Profile_Samples : constant := 3072;

   Feed_Chunk_Max  : constant := 4800;
   Sync_Span       : constant := Sync_Symbols * Profile_Samples + 24;
   Pending_Max     : constant := Sync_Span + 256;
   Buffer_Capacity : constant := Pending_Max + Feed_Chunk_Max;
   Max_Events      : constant := 8;
   Threshold_Acquire : constant := 0.10;
   Threshold_Verify  : constant := 0.07;
   Erasure_Threshold : constant := 0.15;

   type Decoder_Mode is (Searching, Receiving_Header, Receiving_Payload);
   subtype Buffer_Array is Sample_Array (0 .. Buffer_Capacity - 1);
   subtype Header_Array is Nibble_Array (0 .. Header_Wire_Symbols - 1);
   subtype Payload_Nibble_Array is Nibble_Array (0 .. Max_Payload_Symbols);

   type Decoder_State is record
      Buf            : Buffer_Array := (others => 0.0);
      Len            : Natural range 0 .. Buffer_Capacity := 0;
      Pos            : Natural range 0 .. Buffer_Capacity := 0;
      Mode           : Decoder_Mode := Searching;
      Seed           : Word16 := Default_Seed;
      Hop            : Hopper := (State => Default_Seed, Prev => 0);
      Hdr_Index      : Natural range 0 .. Header_Wire_Symbols - 1 := 0;
      Pay_Index      : Natural range 0 .. Max_Payload_Symbols := 0;
      Pay_Length     : Payload_Length := 0;
      Hdr            : Header_Array := (others => 0);
      Pay_Nibs       : Payload_Nibble_Array := (others => 0);
      Pay_Erase      : Boolean_Array (0 .. Max_Payload_Symbols) :=
        (others => False);
      Snr_Sum        : Float := 0.0;
      Snr_Count      : Natural range 0 .. Max_Payload_Symbols
        + Header_Wire_Symbols := 0;
   end record;

   type Event_Kind is (Rx_Payload, Status_Event);
   type Status_Code is (Status_Locked, Status_Header_Error,
                        Status_Crc_Error);

   type Decoder_Event is record
      Kind        : Event_Kind := Status_Event;
      Status      : Status_Code := Status_Locked;
      Payload     : Byte_Array (0 .. Max_Payload - 1) := (others => 0);
      Payload_Len : Natural range 0 .. Max_Payload := 0;
      Snr_Ratio   : Float := 0.0;
      Corrected   : Natural range 0 .. RS_Parity := 0;
   end record;

   type Event_Array is array (1 .. Max_Events) of Decoder_Event;

   procedure Init (State : out Decoder_State; Seed : Word16);

   procedure Feed (State       : in out Decoder_State;
                   Samples     : Sample_Array;
                   Events      : out Event_Array;
                   Event_Count : out Natural)
     with Pre => Samples'First = 0
                 and Samples'Length <= Feed_Chunk_Max
                 and State.Pos <= State.Len
                 and State.Len <= Buffer_Capacity - Feed_Chunk_Max
                 and State.Snr_Sum >= 0.0
                 and State.Snr_Sum <= 4.01E8,
          Post => State.Pos = 0
                  and State.Pos <= State.Len
                  and State.Len <= Pending_Max
                  and State.Snr_Sum >= 0.0
                  and State.Snr_Sum <= 4.01E8
                  and Event_Count <= Max_Events;
end Fhcss_Decoder_Robust;
