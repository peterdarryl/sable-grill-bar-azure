/* Who may do what. Run by the deploy workflow as the Entra administrator of the server.

   Users are created from their ID instead of FROM EXTERNAL PROVIDER, so the server does not
   need permission to search the directory. An application is identified by its client ID, a
   person by their object ID. sqlcmd replaces the $(...) variables. */
DECLARE @sql nvarchar(max);

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'$(FunctionName)')
BEGIN
    SET @sql = N'CREATE USER ' + QUOTENAME(N'$(FunctionName)') + N' WITH SID = '
        + CONVERT(varchar(64), CAST(CAST('$(FunctionClientId)' AS uniqueidentifier) AS varbinary(16)), 1)
        + N', TYPE = E;';
    EXEC (@sql);
END;

-- Load data, nothing else: it cannot change tables or grant access.
SET @sql = N'GRANT SELECT, INSERT, DELETE ON SCHEMA::gold TO ' + QUOTENAME(N'$(FunctionName)') + N';';
EXEC (@sql);

-- Optional reader for Power BI.
IF N'$(ReaderObjectId)' <> N'none'
BEGIN
    IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'$(ReaderName)')
    BEGIN
        SET @sql = N'CREATE USER ' + QUOTENAME(N'$(ReaderName)') + N' WITH SID = '
            + CONVERT(varchar(64), CAST(CAST('$(ReaderObjectId)' AS uniqueidentifier) AS varbinary(16)), 1)
            + N', TYPE = E;';
        EXEC (@sql);
    END;
    SET @sql = N'GRANT SELECT ON SCHEMA::gold TO ' + QUOTENAME(N'$(ReaderName)') + N';'
        + N'GRANT SELECT ON SCHEMA::rpt TO ' + QUOTENAME(N'$(ReaderName)') + N';';
    EXEC (@sql);
END;
GO
